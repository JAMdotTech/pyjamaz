from typing import List

from jamcodec.base import JamBytes
from jamcodec.exceptions import InvalidScaleTypeValueException, RemainingScaleBytesNotEmptyException

from pyjamaz.graypaper_constants import EC_SEGMENT_SIZE, MAXIMUM_NUMBER_EXPORTS_WORK_PACKAGE, PVM_PAGE_SIZE
from pyjamaz.models.state import ServicesState
from pyjamaz.pvm import PVMInterpreter
from pyjamaz.pvm.types import PVMProgram, PVMCode
from pyjamaz.pvm import PVMMemory
from pyjamaz.pvm.constants import ExitReason, ExitCondition, MEM_W, MEM_R, MEM_I
from pyjamaz.pvm.exceptions import PVMMemoryError
from pyjamaz.pvm.invocation import InvocationMutationOutput, PVMLogger
from pyjamaz.hostcalls.constants import HostCallResult, InnerPVMResult
from pyjamaz.hostcalls.models import RefineInvocationContext, IntegratedPVM
from pyjamaz.hostcalls import hostcall
from pyjamaz.hostcalls.gas import compile_cost, gas_cost_by_size, pages_cost, invoke_cost
from pyjamaz.settings import PVM_DEBUGGER

MAX_COMPILED_MODULES = 128
MAX_INNER_MACHINES = 63
SELF_SERVICE = 2**64 - 1


def _historical_preimage(
        services: ServicesState, service_id: int, timeslot: int, preimage_hash: bytes,
) -> bytes | None:
    if 0 <= service_id < 2**32 and services.service_exists(service_id):
        return services.historical_preimage_lookup(service_id, timeslot, preimage_hash)
    return None


@hostcall(gas_cost_by_size(1125, (264, 11)))
def hc_historical_lookup(
        registers: List[int],
        memory: PVMMemory,
        m_e: RefineInvocationContext,
        services: ServicesState,    #GP: bold_d
        service_id: int,    #GP: s
        timeslot: int,  #GP: t
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger | None,
) -> None:
    """GP-0.8.1-section:B.5.2 (Ω_H) | Copy a service preimage at the lookup timeslot.

    Register 7 selects the service. Registers 8–11 give the hash address,
    destination, offset, and requested length. The result in register 7 is
    the full preimage size or ``NONE`` if it was unavailable at that slot.
    Inaccessible guest memory panics.
    """
    logger and logger.hc_regs(f"HISTORICAL_LOOKUP", "refine")
    reg7 = int(registers[7])
    service_account_id = service_id if reg7 == SELF_SERVICE else reg7
    h = int(registers[8])
    o = int(registers[9])

    try:
        preimage_hash = memory.read_bytes(h, 32)
    except PVMMemoryError:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
        return
    preimage = _historical_preimage(services, service_account_id, timeslot, preimage_hash)

    f = min(registers[10], len(preimage or []))
    l = min(registers[11], len(preimage or []) - f)

    if not memory.is_accessible(o, l, MEM_W):
        logger and logger.hc_log("HISTORICAL LOOKUP PANIC", "")
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
    elif preimage is None:
        logger and logger.hc_log("HISTORICAL LOOKUP NONE", "")
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = HostCallResult.NONE.value
    else:
        logger and logger.hc_log("HISTORICAL LOOKUP OK", reg7)
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = len(preimage)
        invocation_output.memory.write_bytes(o, preimage[f:f+l])


@hostcall(3521)
def hc_export(
        registers: List[int],
        memory: PVMMemory,
        m_e: RefineInvocationContext,
        export_segment_offset: int, #GP: c_cedie
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger):

    """
    Export a segment of data into the JAM Data Lake.
    segment: The segment of data to export.
    Returns the export index or Err if the export was unsuccessful.
    --------------------------
    Leest een stuk geheugen uit en plaatst voegt dit toe aan e (export segments)
    """
    logger and logger.hc_regs(f"EXPORT", "refine")

    p = int(registers[7])
    z = min(registers[8], EC_SEGMENT_SIZE)
    data_segment = None #GP: bold_x
    if memory.is_accessible(p, z, MEM_R):
        data_segment = memory.read_bytes(p, z, padding=EC_SEGMENT_SIZE)

    if data_segment is None:
        logger and logger.hc_log("EXPORT PANIC", "")
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
    elif export_segment_offset + len(m_e.export_segments) >= MAXIMUM_NUMBER_EXPORTS_WORK_PACKAGE:
        logger and logger.hc_log("EXPORT FULL", "")
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = HostCallResult.FULL.value
    else:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = export_segment_offset + len(m_e.export_segments)
        m_e.export_segments.append(data_segment)
        logger and logger.hc_log("EXPORT OK", invocation_output.registers[7])


@hostcall(compile_cost)
def hc_compile(
        registers: List[int],
        memory: PVMMemory,
        m_e: RefineInvocationContext,
        services: ServicesState,
        service_id: int,
        timeslot: int,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger | None,
) -> None:
    """GP-0.8.1-section:B.5.2 (Ω_Γ) | Compile a raw PVM code blob.

    Register 7 selects the source. Mode 0 reads the length in register 9 from
    the memory address in register 8. Mode 1 reads a 32-byte preimage hash at
    that address and selects a slice using register 9 for length, register 10
    for offset, and register 11 for the service ID. The self-service sentinel
    selects the caller. The preimage must be available at the lookup timeslot.

    Register 7 receives the lowest free module handle on success, ``FULL``
    when all handles are reserved, ``NONE`` when a preimage is unavailable,
    or ``HUH`` for an invalid mode or code blob. Modules referenced by live
    machines keep their handles reserved. Inaccessible guest memory panics.
    """
    logger and logger.hc_regs('COMPILE', 'refine')

    reserved_handles = m_e.compiled_modules.keys() | {
        machine.module_handle for machine in m_e.inner_pvm_lookup.values()
    }
    invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
    if len(reserved_handles) >= MAX_COMPILED_MODULES:
        invocation_output.registers[7] = HostCallResult.FULL.value
        return

    mode, address, length, offset, owner = map(int, registers[7:12])
    try:
        if mode == 0:
            blob = memory.read_bytes(address, length)
        elif mode == 1:
            preimage_hash = memory.read_bytes(address, 32)
            target = service_id if owner == SELF_SERVICE else owner
            preimage = _historical_preimage(services, target, timeslot, preimage_hash)
            if preimage is None:
                invocation_output.registers[7] = HostCallResult.NONE.value
                return
            blob = preimage[offset:offset + length]
        else:
            invocation_output.registers[7] = HostCallResult.HUH.value
            return
    except PVMMemoryError:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
        return

    try:
        code = PVMCode.from_jam_bytes(JamBytes(blob))
    except (InvalidScaleTypeValueException, RemainingScaleBytesNotEmptyException, ValueError, IndexError):
        invocation_output.registers[7] = HostCallResult.HUH.value
        return
    if not code.is_valid():
        invocation_output.registers[7] = HostCallResult.HUH.value
        return

    handle = next(index for index in range(MAX_COMPILED_MODULES) if index not in reserved_handles)
    m_e.compiled_modules[handle] = code
    invocation_output.registers[7] = handle


@hostcall(1862)
def hc_machine(
        registers: List[int],
        memory: PVMMemory,
        m_e: RefineInvocationContext,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger | None,
) -> None:
    """GP-0.8.1-section:B.5.2 (Ω_M) | Instantiate a compiled module.

    Register 7 supplies the compiled module handle and register 8 supplies
    the initial program counter, which must be an instruction boundary.
    The new machine starts with empty memory. Register 7 receives its handle,
    ``FULL`` if the machine table is full, ``WHO`` if the module is unknown,
    or ``HUH`` if the program counter is invalid.
    """
    logger and logger.hc_regs('MACHINE', 'refine')

    handle, pc = map(int, registers[7:9])
    invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
    if len(m_e.inner_pvm_lookup) >= MAX_INNER_MACHINES:
        invocation_output.registers[7] = HostCallResult.FULL.value
        return

    code = m_e.compiled_modules.get(handle)
    if code is None:
        invocation_output.registers[7] = HostCallResult.WHO.value
    elif not code.is_valid(pc):
        invocation_output.registers[7] = HostCallResult.HUH.value
    else:
        machine_id = next(index for index in range(MAX_INNER_MACHINES) if index not in m_e.inner_pvm_lookup)
        m_e.inner_pvm_lookup[machine_id] = IntegratedPVM(
            code=code,
            memory=type(memory)(),
            program_counter=pc,
            module_handle=handle,
        )
        invocation_output.registers[7] = machine_id


@hostcall(gas_cost_by_size(377, (336, 10)))
def hc_peek(
        registers: List[int],
        memory: PVMMemory,
        m_e: RefineInvocationContext,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger):
    """
    Inspect the raw memory of an inner PVM.
    vm_handle: The handle of the PVM whose memory to inspect.
    inner_src: The address in the PVM's memory to start reading from.
    len: The number of bytes to read.
    Returns the data in the PVM vm_handle at memory inner_src or Err if the inspection failed.
    --------------------------
    Leest een stuk geheugen uit een inner PVM instance
    """
    logger and logger.hc_regs(f"PEEK", "refine")

    n = registers[7]  # pvm handle (UInt64)
    o = int(registers[8])  # outer dst address (UInt32 for memory access)
    s = int(registers[9])  # inner src address (UInt32 for inner memory)
    z = registers[10]  # length (UInt64)

    logger and logger.hc_log("PEEK start", f'n={n} o={o} s={s} z={z}')

    if not memory.is_accessible(o, z, MEM_W):
        logger and logger.hc_log("PEEK PANIC", "")
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
    elif n not in m_e.inner_pvm_lookup:
        logger and logger.hc_log("PEEK WHO", "")
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = HostCallResult.WHO.value
    elif not m_e.inner_pvm_lookup[n].memory.is_accessible(s, z, MEM_R):
        logger and logger.hc_log("PEEK OOB", f"s={s} z={z}")
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = HostCallResult.OOB.value
    else:
        data = m_e.inner_pvm_lookup[n].memory.read_bytes(s, z)
        invocation_output.memory.write_bytes(o, data)

        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = HostCallResult.OK.value
        logger and logger.hc_log("PEEK OK", invocation_output.registers[7])


@hostcall(gas_cost_by_size(297, (224, 10)))
def hc_poke(
        registers: List[int],
        memory: PVMMemory,
        m_e: RefineInvocationContext,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger):
    """
    Copy some data into the memory of an inner PVM.
    vm_handle: The handle of the PVM whose memory to mutate.
    outer_src: The data to be copied.
    inner_dst: The address in memory of inner PVM vm_handle to copy the data to.
    Returns Ok on success or Err if the inspection failed.
    --------------------------
    Plaatst een stuk geheugen in een inner PVM instance
    """
    logger and logger.hc_regs(f"POKE", "refine")

    n = registers[7]  # pvm handle (UInt64)
    s = int(registers[8])  # outer src address (UInt32 for memory access)
    o = int(registers[9])  # inner dst address (UInt32 for inner memory)
    z = registers[10]  # length (UInt64)

    if not memory.is_accessible(s, z, MEM_R):
        logger and logger.hc_log("POKE PANIC", "")
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
    elif n not in m_e.inner_pvm_lookup:
        logger and logger.hc_log("POKE WHO", "")
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = HostCallResult.WHO.value
    elif not m_e.inner_pvm_lookup[n].memory.is_accessible(o, z, MEM_W):
        logger and logger.hc_log("POKE RESUME OOB", "")
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = HostCallResult.OOB.value
    else:
        data = memory.read_bytes(s, z)
        m_e.inner_pvm_lookup[n].memory.write_bytes(o, data)

        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = HostCallResult.OK.value
        logger and logger.hc_log("POKE RESUME OK", "")


@hostcall(pages_cost)
def hc_pages(
        registers: List[int],
        memory: PVMMemory,
        m_e: RefineInvocationContext,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger):

    """
    Initialize memory pages in an inner PVM with zeros, allocating if needed.
    - `vm_handle`: The handle of the PVM whose memory to mutate.
    - `page`: The index of the first page of inner PVM `vm_handle` to initialize.
    - `count`: The number of pages to initialize.
    Returns `Ok` on success or `Err` if the operation failed.
    Pages are initialized to be filled with zeroes. If the pages are not yet allocated, they will
    be allocated.
    --------------------------
    Alloceert een stuk geheugfen van een inner PVM instance
    """
    logger and logger.hc_regs(f"PAGES", "refine")

    n = registers[7]  # pvm handle (UInt64)
    p = int(registers[8])  # page index (UInt64)
    c = int(registers[9])  # count (UInt64)
    r = registers[10] # variant (UInt64)

    mem: PVMMemory = None
    if n in m_e.inner_pvm_lookup:
        mem = m_e.inner_pvm_lookup[n].memory

    invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)

    if mem is None:
        logger and logger.hc_log("PAGES WHO", "")
        invocation_output.registers[7] = HostCallResult.WHO.value
    elif r > 4 or p < 16 or p + c >= 2**32 // PVM_PAGE_SIZE:
        logger and logger.hc_log("PAGES HUH", "")
        invocation_output.registers[7] = HostCallResult.HUH.value
    elif r > 2 and not mem.is_accessible(p * PVM_PAGE_SIZE, c * PVM_PAGE_SIZE, MEM_R):
        # Note: for r > 2 (preserve operations), pages must already be accessible (not None) because we're preserving their content
        logger and logger.hc_log("PAGES HUH (pages are null, cannot preserve)", "")
        invocation_output.registers[7] = HostCallResult.HUH.value
    else:
        logger and logger.hc_log("PAGES OK", r)
        invocation_output.registers[7] = HostCallResult.OK.value

        if r == 0:
            acl = MEM_I
        elif r == 1 or r == 3:
            acl = MEM_R
        elif r == 2 or r == 4:
            acl = MEM_W

        try:
            if r < 3:
                mem.zero(p, c, acl)
            mem.change_acl(p, c, acl)
        except PVMMemoryError:
            logger and logger.hc_log("PAGES PANIC", "huhhhhh???")
            invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)


@hostcall(invoke_cost)
def hc_invoke(
        registers: List[int],
        memory: PVMMemory,
        m_e: RefineInvocationContext,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger):
    """
    Invoke an inner PVM.
    vm_handle: The handle of the PVM to invoke.
    gas: The maximum amount of gas which the inner PVM may use in this invocation.
    regs: The initial register values of the inner PVM.
    Returns the outcome of the invocation, together with any remaining gas, and the final register values.
    """
    n, o = int(registers[7]), int(registers[8])
    if not memory.is_accessible(o, 112, MEM_W):
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
        return
    invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
    if n not in m_e.inner_pvm_lookup:
        invocation_output.registers[7] = HostCallResult.WHO.value
        return

    frame = memory.read_bytes(o, 112)
    gas = int.from_bytes(frame[:8], 'little')
    reg = [int.from_bytes(frame[i:i + 8], 'little') for i in range(8, 112, 8)]
    inner = m_e.inner_pvm_lookup[n]
    pvm = PVMInterpreter(PVMProgram(code=inner.code, registers=reg, memory=inner.memory), logger=PVM_DEBUGGER)
    pvm.gas_paid = inner.gas_paid
    pvm.invoke(inner.program_counter, gas)
    result = pvm.get_exit_condition()
    invocation_output.gas_limit += int(pvm.gas)
    frame = int(pvm.gas).to_bytes(8, 'little') + b''.join(int(r).to_bytes(8, 'little') for r in pvm.reg)
    invocation_output.memory.write_bytes(o, frame)
    inner.memory = pvm.mem
    inner.gas_paid = pvm.gas_paid
    inner.program_counter = int(pvm.pc)
    outcomes = {
        ExitReason.host_halt: InnerPVMResult.HOST,
        ExitReason.page_fault: InnerPVMResult.FAULT,
        ExitReason.out_of_gas: InnerPVMResult.OOG,
        ExitReason.panic: InnerPVMResult.PANIC,
        ExitReason.halt: InnerPVMResult.HALT,
    }
    invocation_output.registers[7] = outcomes[result.reason].value
    if result.reason in (ExitReason.host_halt, ExitReason.page_fault):
        invocation_output.registers[8] = result.value
    if result.reason == ExitReason.host_halt:
        inner.program_counter += int(pvm.skip_len)
    elif result.reason in (ExitReason.halt, ExitReason.panic):
        inner.program_counter = 0



@hostcall(335)
def hc_expunge(
        registers: List[int],
        memory: PVMMemory,
        m_e: RefineInvocationContext,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger | None,
) -> None:
    """GP-0.8.1-section:B.5.2 (Ω_X) | Remove the handle given in register 8.

    Mode 0 in register 7 deletes an inner machine and returns its final
    instruction counter in register 7. Mode 1 removes a compiled module
    from the available modules and returns ``OK``. Existing instances keep
    the module's code and reserve its handle until they are removed.
    A missing handle returns ``WHO`` and an unknown mode returns ``HUH``.
    """
    logger and logger.hc_regs('EXPUNGE', 'refine')

    invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
    mode, handle = map(int, registers[7:9])
    if mode == 0:
        machine = m_e.inner_pvm_lookup.pop(handle, None)
        result = HostCallResult.WHO.value if machine is None else machine.program_counter
    elif mode == 1:
        module = m_e.compiled_modules.pop(handle, None)
        result = HostCallResult.WHO.value if module is None else HostCallResult.OK.value
    else:
        result = HostCallResult.HUH.value
    invocation_output.registers[7] = result
