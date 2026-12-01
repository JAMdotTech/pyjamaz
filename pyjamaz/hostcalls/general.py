from typing import List, Optional

from jamcodec.types import U64, U32, VarInt64, U8, U16, Vec, Bytes
from pyjamaz import graypaper_constants as gp_const
from pyjamaz.exceptions import StateKeyNoResult
from pyjamaz.models.common import WorkPackage, WorkItem, AccumulationInput
from pyjamaz.models.state import ServiceAccount, ServicesState
from pyjamaz.pvm.constants import ExitCondition, ExitReason, MEM_W, MEM_R, PVM_PAGE_SIZE, PVM_INIT_ZONE_SIZE
from pyjamaz.pvm.exceptions import PVMMemoryError
from pyjamaz.pvm.invocation import InvocationMutationOutput, PVMLogger
from pyjamaz.pvm import PVMMemory
from pyjamaz.hostcalls.constants import HostCallResult
from pyjamaz.hostcalls import hostcall
from pyjamaz.hostcalls.gas import GAS_QUERY_COST, gas_cost_by_size, fetch_cost


U64_MAX = 2 ** 64


def hc_grow_heap(
        registers: List[int],
        memory: PVMMemory,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger | None,
) -> None:
    """GP-0.8.1-section:B.5.1 (Ω_R) | Grow the writable heap in pages.

    Register 7 supplies the requested end page and receives the effective end
    page. Requests at or below the current end or beyond the heap limit query
    the current end and pay only the base charge. Out of gas consumes the
    remaining gas without growing the heap (B.14–B.15).
    """
    a = int(memory.heap_base) // PVM_PAGE_SIZE  # heap page index (inclusive)
    # Reserve whole zones for the stack while keeping its mapped pages in place.
    stack_base = int(memory.stack_base) // PVM_INIT_ZONE_SIZE * PVM_INIT_ZONE_SIZE
    b = (stack_base - PVM_INIT_ZONE_SIZE) // PVM_PAGE_SIZE  # Exclusive heap end, before the guard zone.
    h = a + sum(a <= page < b for page in memory.pages_w)  # current heap end
    requested_size = int(registers[7])
    gas = int(invocation_output.gas_limit)
    query = requested_size <= h or requested_size > b
    end = h if query else requested_size
    cost = 275 + (end - h) * 121
    invocation_output.gas_limit = max(0, gas - cost)

    if gas < cost:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.out_of_gas)
        return

    invocation_output.registers[7] = end
    invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
    if not query:
        memory.change_acl(a, end - a, MEM_W)
        memory.heap_ptr = end * PVM_PAGE_SIZE


@hostcall(GAS_QUERY_COST)
def hc_gas(
        registers: List[int],
        memory: PVMMemory,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger):
    """
    GP-0.8.1-section:B.5.1 (Ω_G) | Query remaining gas after charging for this call.

    Returns the remaining gas in register 7.

    Parameters
    ----------
    registers: List[int]
    memory: PVMMemory
    invocation_output: InvocationMutationOutput
    logger: PVMLogger

    Returns
    ----------
    None
    """
    logger and logger.hc_regs(f"GAS", "general")
    invocation_output.registers[7] = invocation_output.gas_limit
    invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)


@hostcall(gas_cost_by_size(600, (248, 11)))
def hc_lookup(
        registers: List[int],
        memory: PVMMemory,
        service: ServiceAccount,
        service_id: int,
        services: ServicesState,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger):
    """
    GP-0.8.1-section:B.5.3 (Ω_L) | Copy a slice of a service preimage to guest memory.

    Register 8 points to the 32-byte preimage hash. Registers 9–11 specify
    the destination, offset, and requested length. Register 7 receives the
    full size of the preimage or ``NONE`` when it is unavailable.

    Parameters
    ----------
    registers: List[int]
    memory: PVMMemory
    service: ServiceAccount
    service_id: int
    services: ServicesState
    invocation_output: InvocationMutationOutput
    logger: PVMLogger

    Returns
    ----------
    None
    """
    logger and logger.hc_regs(f"LOOKUP", "general")
    reg7 = registers[7]
    if reg7 == service_id or reg7 == U64_MAX - 1:
        service_account_id = service_id
        service_account = service
    else:
        service_account_id = int(reg7)
        try:
            service_account = services.retrieve_service_account(service_account_id)  # GP: bold_a
        except StateKeyNoResult:
            service_account = None  # bold_a = ∅

    preimage_hash = int(registers[8])  # GP: h (offset to read image hash from pvm mem)
    o = int(registers[9])  # offset to write image data to in pvm mem

    preimage_hash_unreadable = not memory.is_accessible(preimage_hash, 32, MEM_R) # GP: bold_v = ∇
    preimage_bytes = None # GP: bold_v = ∅
    if not preimage_hash_unreadable and service_account is not None:
        try:
            preimage_bytes = services.retrieve_preimage(
                service_account_id,
                memory.read_bytes(preimage_hash, 32)
            )
        except StateKeyNoResult:
            preimage_bytes = None

    f = min(registers[10], len(preimage_bytes or bytes()))
    l = min(registers[11], len(preimage_bytes or bytes()) - f)
    preimage_writable = memory.is_accessible(o, l, MEM_W)

    if preimage_hash_unreadable or not preimage_writable:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
        logger and logger.hc_log("LOOKUP PANIC", f"s={service_account_id} h={preimage_hash} len(v)=none")
    elif preimage_bytes is None:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = HostCallResult.NONE.value
        logger and logger.hc_log("LOOKUP NONE", f"s={service_account_id} h={preimage_hash} len(v)=none")
    else:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = len(preimage_bytes)
        if l:
            invocation_output.memory.write_bytes(o, preimage_bytes[f:f + l])
        logger and logger.hc_log("LOOKUP OK",
                           f"s={service_account_id} h={preimage_hash} len(v)={len(preimage_bytes)} write_bytes({o},{o + l})")

@hostcall(gas_cost_by_size(2407, (1736, 9), (248, 12)))
def hc_read(
        registers: List[int],
        memory: PVMMemory,
        service: ServiceAccount,
        service_id: int,
        services: ServicesState,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger):
    """
    GP-0.8.1-section:B.5.3 (Ω_R) | Copy a slice of a service storage item.

    Registers 8–9 point to the storage key. Registers 10–12 specify the
    destination, offset, and requested length. Register 7 receives the full
    size of the stored value or ``NONE`` when it is unavailable.

    Parameters
    ----------
    registers: List[int]
    memory: PVMMemory
    service: ServiceAccount
    service_id: int
    services: ServicesState
    invocation_output: InvocationMutationOutput
    logger: PVMLogger

    Returns
    ----------
    None
    """
    logger and logger.hc_regs(f"READ", "general")
    reg7 = registers[7]
    if reg7 == U64_MAX - 1:
        target_service_id = service_id
    else:
        target_service_id = int(reg7)

    # gp: bold_a
    # TODO not really necessary because retrieve_storage_item will raise StateKeyNoResult anyway, but here for GP ref
    try:
        if target_service_id == service_id:
            service_account = service
        else:
            service_account = services.retrieve_service_account(target_service_id)
    except StateKeyNoResult as e:
        service_account = None  # GP: bold_a = ∅

    k_o = int(registers[8])  # offset to read from memory
    k_z = int(registers[9])  # length to read from memory
    o = int(registers[10])   # offset where to write to in pvm mem

    # GP: bold_v (storage_item)
    storage_key = None
    storage_item_mem_error = False

    try:
        storage_key = memory.read_bytes(k_o, k_z) if k_z else b''
        if service_account is not None:
            storage_item = services.retrieve_storage_item(service_account_id=target_service_id, storage_item_hash=storage_key)
        else:
            storage_item = None
    except StateKeyNoResult:
        storage_item = None  # bold_v = ∅
    except PVMMemoryError:
        storage_item_mem_error = True  # bold_v = ∇
        storage_item = None

    f = min(registers[11], len(storage_item or bytes()))
    l = min(registers[12], len(storage_item or bytes()) - f)
    mem_writable = memory.is_accessible(o, l, MEM_W)

    if storage_item_mem_error or not mem_writable:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
        logger and logger.hc_log("READ PANIC", f"s={target_service_id} k={storage_key and storage_key.hex() or ''}")
    elif storage_item is None:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = HostCallResult.NONE.value
        logger and logger.hc_log("READ NONE", f"s={target_service_id} k={storage_key and storage_key.hex() or ''}")
    else:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = len(storage_item)
        if l:
            invocation_output.memory.write_bytes(o, storage_item[f:f + l])
        logger and logger.hc_log("READ OK",
                           f"s={target_service_id} k={storage_key.hex()} len={len(storage_item)} write_bytes({o}, {o + l})")


@hostcall(gas_cost_by_size(2442, (3358, 9), (216, 11)))
def hc_write(
        registers: List[int],
        memory: PVMMemory,
        service: ServiceAccount,
        service_id: int,
        services: ServicesState,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger | None,
        *,
        modified_accounts: set[int] | None = None,
) -> None:
    """GP-0.8.1-section:B.5.3 (Ω_W) | Write or delete a service storage item.

    The caller may write its own storage or the storage of a service it
    supervises. A zero-length value deletes the item. On success, register 7
    receives the previous value's length or ``NONE`` if the key was absent.

    Parameters
    ----------
    registers: List[int]
        Target service in register 7 and key and value address/length pairs in
        registers 8–11. The self-service sentinel selects the caller.
    memory: PVMMemory
        Guest memory containing the key and value.
    service: ServiceAccount
        The calling service account.
    service_id: int
        The calling service's identifier.
    services: ServicesState
        The accumulation state used for storage and account updates.
    invocation_output: InvocationMutationOutput
        Receives the status and result register. Inaccessible guest memory
        causes a panic. ``WHO``, ``HUH``, and ``FULL`` report a missing target,
        a caller without write authority, and a footprint that exceeds the
        combined balance or a storage counter's range.
    logger: PVMLogger | None
        Optional PVM trace logger.
    modified_accounts: set[int] | None
        Receives the target ID when the storage update succeeds.

    Returns
    -------
    None
    """
    logger and logger.hc_regs("WRITE", "accumulate")
    target, key_address, key_size, value_address, value_size = map(int, registers[7:12])
    target = service_id if target == U64_MAX - 1 else target
    try:
        key = memory.read_bytes(key_address, key_size) if key_size else b''
        value = memory.read_bytes(value_address, value_size) if value_size else b''
    except PVMMemoryError:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
        return

    invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
    try:
        account = service if target == service_id else services.retrieve_service_account(target)
    except StateKeyNoResult:
        invocation_output.registers[7] = HostCallResult.WHO.value
        return
    if service_id not in (target, services.effective_supervisor(target, account)):
        invocation_output.registers[7] = HostCallResult.HUH.value
        return

    try:
        previous = services.retrieve_storage_item(target, key)
    except StateKeyNoResult:
        previous = None
    # Update the candidate footprint before checking the required balance.
    if value:
        if previous is None:
            account.update_footprint_add_storage_item(len(key), len(value))
        else:
            account.update_footprint_update_storage_item(len(previous), len(value))
    elif previous is not None:
        account.update_footprint_remove_storage_item(len(key), len(previous))

    if not account.can_cover_footprint():
        invocation_output.registers[7] = HostCallResult.FULL.value
        return
    if value:
        services.store_storage_item(target, key, value)
    elif previous is not None:
        services.delete_storage_item(target, key)

    services.store_service_account(target, account)
    if modified_accounts is not None:
        modified_accounts.add(target)
    invocation_output.registers[7] = HostCallResult.NONE.value if previous is None else len(previous)


@hostcall(703)
def hc_info(
        registers: List[int],
        memory: PVMMemory,
        service: ServiceAccount,
        service_id: int,
        services: ServicesState,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger):
    """
    GP-0.8.1-section:B.5.3 (Ω_I) | Copy a slice of encoded service account data.

    The encoding includes the supervisor ID, its creation slot, and the
    supervisor balance. Register 7 receives its full length or ``NONE`` when
    the service is missing.

    Parameters
    ----------
    registers: List[int]
    memory: PVMMemory
    service: ServiceAccount
    service_id: int
    services: ServicesState
    invocation_output: InvocationMutationOutput
    logger: PVMLogger

    Returns
    ----------
    None
    """
    logger and logger.hc_regs(f"INFO", "general")
    reg7 = registers[7]
    # GP: bold_t
    try:
        if reg7 == U64_MAX - 1:
            service_account = services.retrieve_service_account(service_id)
        else:
            target_service_id = int(reg7)
            service_account = services.retrieve_service_account(target_service_id)
    except StateKeyNoResult:
        service_account = None  # GP: t = ∅

    o = int(registers[8])

    service_account_bytes = None  # GP: bold_v
    if service_account is not None:
        # GP: bold_v
        service_account_bytes = service_account.code_hash
        service_account_bytes += U32.encode(service_account.supervisor).to_bytes()
        service_account_bytes += U32.encode(service_account.supervisor_creation_slot).to_bytes()
        service_account_bytes += U64.encode(service_account.balance).to_bytes()
        service_account_bytes += U64.encode(service_account.supervisor_balance).to_bytes()
        service_account_bytes += U64.encode(service_account.threshold_balance).to_bytes()
        service_account_bytes += U64.encode(service_account.gas_limit_accumulate).to_bytes()
        service_account_bytes += U64.encode(service_account.gas_limit_on_transfer).to_bytes()
        service_account_bytes += U64.encode(service_account.footprint_storage_bytes).to_bytes()
        service_account_bytes += U32.encode(service_account.footprint_storage_items).to_bytes()
        service_account_bytes += U64.encode(service_account.deposit_offset).to_bytes()
        service_account_bytes += U32.encode(service_account.creation_slot).to_bytes()
        service_account_bytes += U32.encode(service_account.last_accumulation_slot).to_bytes()
        service_account_bytes += U32.encode(service_account.parent_service).to_bytes()

    f = min(registers[9], len(service_account_bytes or bytes()))
    l = min(registers[10], len(service_account_bytes or bytes()) - f)
    mem_writable = memory.is_accessible(o, l, MEM_W)

    if not mem_writable:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
        logger and logger.hc_log("INFO PANIC", f"s={service_id}")
    elif service_account_bytes is None:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = HostCallResult.NONE.value
        logger and logger.hc_log("INFO NONE", f"s={service_id} bytes=none")
    else:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = len(service_account_bytes)
        if l:
            invocation_output.memory.write_bytes(o, service_account_bytes[f:f + l])
        logger and logger.hc_log("INFO OK", f"s={service_id} bytes={len(service_account_bytes)}")


@hostcall(fetch_cost)
def hc_fetch(
        registers: List[int],
        memory: PVMMemory,
        work_package: Optional[WorkPackage],    #GP: p
        entropy: Optional[bytes], # GP: n
        authorizer_output: Optional[bytes], # GP: bold_r
        work_item_index: Optional[int],    #GP: i
        work_item_segs: Optional[List[List[bytes]]], #GP: i_flat
        extrinsics: Optional[List[List[bytes]]], # GP: x_flat
        accumulation_inputs: Optional[List[AccumulationInput]], #GP: bold_o
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger):
    """
    GP-0.8.1-section:B.5.1 (Ω_Y) | Copy a slice of data exposed by the invocation.

    Fetch the data defined by this Fetch into the given target buffer.
    target: The buffer to write the fetched data into.
    skip: The number of bytes to skip from the start of the data to be fetched.
    Returns the full length of the data which is being fetched. If this is smaller than the target's length, then some of the buffer will not be written to. If the request does not identify any data to be fetched (e.g. because an index is out of range) then returns None.

    Parameters
    ----------
    registers: List[int]
    memory: PVMMemory
    work_package: Optional[WorkPackage]
    entropy: Optional[bytes]
    authorizer_output: Optional[bytes]
    work_item_index: Optional[int]
    work_item_segs: Optional[List[List[bytes]]]
    extrinsics: Optional[List[List[bytes]]]
    accumulation_inputs: Optional[List[AccumulationInput]]
    invocation_output: InvocationMutationOutput
    logger: PVMLogger

    Returns
    ----------
    None
    """

    logger and logger.hc_regs(f"FETCH", "general")

    w7 = int(registers[7])   # writeAddr (memory address)
    w8 = registers[8]              # first (UInt64)
    w9 = registers[9]              # len (UInt64)
    w10 = registers[10]            # kind (UInt64)
    w11 = registers[11]            # index1 (UInt64)
    w12 = registers[12]            # index2 (UInt64)

    logger and logger.hc_log(
        "FETCH input",
        f"kind={w10} idx={w11} len={w12} "
        f"acc_inputs={'none' if accumulation_inputs is None else len(accumulation_inputs)} "
        f"extrinsics={'none' if extrinsics is None else len(extrinsics)} "
        f"work_package={'yes' if work_package else 'no'} "
        f"authorizer_output={'yes' if authorizer_output else 'no'} "
        f"work_item_index={work_item_index}"
    )

    def serialize_work_item(work_item: WorkItem) -> bytes:
        """
        Function S

        Parameters
        ----------
        work_item

        Returns
        -------
        bytes
        """
        return (
            work_item.service.to_bytes(length=4, byteorder='little') + work_item.code_hash +
            work_item.refine_gas_limit.to_bytes(length=8, byteorder='little') +
            work_item.accumulate_gas_limit.to_bytes(length=8, byteorder='little') +
            work_item.export_count.to_bytes(length=2, byteorder='little') +
            len(work_item.import_segments).to_bytes(length=2, byteorder='little') +
            len(work_item.extrinsic).to_bytes(length=2, byteorder='little') +
            len(work_item.payload).to_bytes(length=4, byteorder='little')
        )

    bold_v = None

    if w10 == 0:
        # GP Constants
        const_bytes = (
                U64.encode(gp_const.MINIMUM_BALANCE_ITEM) +
                U64.encode(gp_const.MINIMUM_BALANCE_OCTET) +
                U64.encode(gp_const.MINIMUM_BALANCE_SERVICE) +
                U16.encode(gp_const.CORE_COUNT) +
                U32.encode(gp_const.PREIMAGE_EXPUNGE_TIMESLOTS) +
                U32.encode(gp_const.EPOCH_TIMESLOTS) +
                U64.encode(gp_const.GAS_ACCUMULATION) +
                U64.encode(gp_const.GAS_INVOKE) +
                U64.encode(gp_const.GAS_REFINE) +
                U64.encode(gp_const.GAS_TOTAL) +
                U16.encode(gp_const.HISTORY) +
                U16.encode(gp_const.MAXIMUM_WORK_ITEMS) +
                U16.encode(gp_const.MAXIMUM_DEPENDENCIES_WORK_REPORT) +
                U16.encode(gp_const.MAXIMUM_EXTRINSIC_TICKETS) +
                U32.encode(gp_const.MAXIMUM_AGE_LOOKUP_ANCHOR) +
                U16.encode(gp_const.MAXIMIM_AUTHORIZATION_POOL_ITEMS) +
                U16.encode(gp_const.SLOT_PERIOD) +
                U16.encode(gp_const.MAXIMUM_AUTHORIZATION_QUEUE_ITEMS) +
                U16.encode(gp_const.ROTATION_PERIOD_CORE) +
                U16.encode(gp_const.MAXIMUM_NUMBER_EXTRINSICS_WORK_PACKAGE) +
                U16.encode(gp_const.UNAVAILABLE_WORK_REPLACEMENT_PERIOD) +
                U32.encode(gp_const.MAXIMUM_SIZE_IS_AUTH_CODE) +
                U32.encode(gp_const.MAXIMUM_WORK_PACKAGE_INPUT_SIZE) +
                U32.encode(gp_const.MAXIMUM_SIZE_SERVICE_CODE) +
                U32.encode(gp_const.MAXIMUM_NUMBER_IMPORTS_WORK_PACKAGE) +
                U32.encode(gp_const.MAXIMUM_SIZE_ENCODED_WORK_REPORT) +
                U32.encode(gp_const.SIZE_TRANSFER_MEMO) +
                U32.encode(gp_const.MAXIMUM_NUMBER_EXPORTS_WORK_PACKAGE) +
                U32.encode(gp_const.TICKET_SUBMISSION_END_SLOT)
        )
        bold_v = const_bytes.to_bytes()

    elif entropy is not None and w10 == 1:
        bold_v = entropy

    elif authorizer_output is not None and w10 == 2:
        # authorizer_output
        bold_v = authorizer_output

    elif extrinsics is not None and w10 == 3 and w11 < len(extrinsics) and w12 < len(extrinsics[w11]):
        # AnyExtrinsic
        bold_v = extrinsics[w11][w12]

    elif extrinsics is not None and work_item_index is not None and w10 == 4 and w11 < len(extrinsics[work_item_index]):
        # OurExtrinsic
        bold_v = extrinsics[work_item_index][w11]

    elif work_item_segs is not None and w10 == 5 and w11 < len(work_item_segs) and w12 < len(work_item_segs[w11]):
        bold_v = work_item_segs[w11][w12]

    elif work_item_segs is not None and work_item_index is not None and w10 == 6 and \
            work_item_index < len(work_item_segs) and w11 < len(work_item_segs[work_item_index]):

        bold_v = work_item_segs[work_item_index][w11]

    elif work_package is not None and w10 == 7:
        bold_v = work_package.to_jam_bytes().to_bytes()

    elif work_package is not None and w10 == 8:
        bold_v = work_package.authorizer_config

    elif work_package is not None and w10 == 9:
        bold_v = work_package.authorization

    elif work_package is not None and w10 == 10:
        bold_v = work_package.context.to_jam_bytes().to_bytes()

    elif work_package is not None and w10 == 11:
        serialized_work_items = [serialize_work_item(w) for w in work_package.items]
        bold_v = VarInt64.encode(len(serialized_work_items)).to_bytes() + b''.join(serialized_work_items)

    elif work_package is not None and w10 == 12 and w11 < len(work_package.items):
        bold_v = serialize_work_item(work_package.items[w11])

    elif work_package is not None and w10 == 13 and w11 < len(work_package.items):
        bold_v = work_package.items[w11].payload

    elif accumulation_inputs is not None and w10 == 14:
        encoded_inputs = [a.to_jam_bytes() for a in accumulation_inputs]
        bold_v = Vec(AccumulationInput.to_codec_def()).encode(encoded_inputs).to_bytes()
        logger and logger.hc_log("FETCH DEBUG", f"kind=14 accumulation_inputs count={len(accumulation_inputs)} encoded_len={len(bold_v)}")

    elif accumulation_inputs is not None and w10 == 15 and w11 < len(accumulation_inputs):
        bold_v = accumulation_inputs[w11].to_jam_bytes().to_bytes()
        logger and logger.hc_log("FETCH DEBUG", f"kind=15 index={w11} of {len(accumulation_inputs)} encoded_len={len(bold_v)}")
    else:
        bold_v = None
        # Debug: log why we got None
        if w10 == 14:
            logger and logger.hc_log("FETCH DEBUG", f"kind=14 NONE: accumulation_inputs is {'None' if accumulation_inputs is None else f'len={len(accumulation_inputs)}'}")
        elif w10 == 15:
            logger and logger.hc_log("FETCH DEBUG", f"kind=15 NONE: accumulation_inputs is {'None' if accumulation_inputs is None else f'len={len(accumulation_inputs)}'} index={w11}")

    o = w7
    bold_v_len = len(bold_v) if bold_v is not None else 0
    f = min(w8, bold_v_len)
    l = min(w9, bold_v_len - f)

    if not memory.is_accessible(o, l, MEM_W):
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
        logger and logger.hc_log("FETCH PANIC", f"kind={w10}")
    elif bold_v is None:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = HostCallResult.NONE.value
        logger and logger.hc_log("FETCH result", f"NONE (index1={w11} index2={w12})")
    else:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = len(bold_v)
        invocation_output.memory.write_bytes(o, bold_v[f:f+l])
        logger and logger.hc_log("FETCH result", f"OK kind={w10} wrote={l}bytes f={f} l={l} from len={len(bold_v)}")


def hc_not_found(
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger):
    logger and logger.hc_regs(f"NOT_FOUND", "general")
    gas_remaining = int(invocation_output.gas_limit) - 1000
    invocation_output.gas_limit = max(0, gas_remaining)
    invocation_output.exit_condition = ExitCondition(
        reason=ExitReason.out_of_gas if gas_remaining < 0 else ExitReason.resume)
    invocation_output.registers[7] = HostCallResult.WHAT.value
