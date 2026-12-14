from unittest.mock import Mock
import warnings

import numpy as np
import pytest

from jamcodec.base import JamBytes
from jamcodec.types import VarInt64

from pyjamaz.hostcalls.constants import HostCallResult, InnerPVMResult
from pyjamaz.hostcalls.general import hc_not_found
from pyjamaz.hostcalls.models import RefineInvocationContext
from pyjamaz.hostcalls.refine import hc_compile, hc_expunge, hc_invoke, hc_machine
from pyjamaz.models.state import ServicesState
from pyjamaz.pvm import PVMInterpreter, PVMMemory, types as pvm_types
from pyjamaz.pvm.constants import ExitCondition, ExitReason, MEM_R, MEM_W, Opcode, PVM_PAGE_SIZE
from pyjamaz.pvm.exceptions import PVMMemoryError
from pyjamaz.pvm.gas_model import instruction_registers
from pyjamaz.pvm.invocation import InvocationMutationOutput
from pyjamaz.pvm.types import PVMCode, PVMProgram


def code_header(jump_table_entries=0, code_length=1, entry_width=1):
    return (
        VarInt64.encode(jump_table_entries).to_bytes()
        + bytes((entry_width,))
        + VarInt64.encode(code_length).to_bytes()
    )


OVERSIZED_HEADERS = [
    pytest.param(code_header(code_length=2**25 + 1), "code length", id="code"),
    pytest.param(code_header(jump_table_entries=2**24 + 1), "jump table", id="jump-table"),
    pytest.param(code_header(code_length=2**64 - 1), "code length", id="u64-code"),
    pytest.param(code_header(jump_table_entries=2**64 - 1), "jump table", id="u64-jump-table"),
    pytest.param(code_header(entry_width=5), "entry width", id="jump-table-entry-width"),
]


def fail_payload(*args, **kwargs):
    pytest.fail("Oversized PVM payload must be rejected before decoding or allocating it")


@pytest.mark.parametrize("header,error", OVERSIZED_HEADERS)
@pytest.mark.parametrize("strict_decoding", [False, True])
def test_oversized_header_rejected_before_payload(monkeypatch, header, error, strict_decoding):
    monkeypatch.setattr(pvm_types, "Array", fail_payload)
    with pytest.raises(ValueError, match=error):
        PVMCode.from_jam_bytes(JamBytes(header), strict_decoding=strict_decoding)


@pytest.mark.parametrize("jump_table_entries,code_length", [
    (0, 2**25),
    (2**24, 1),
    (2**24, 2**25),
])
def test_limits_are_inclusive_without_allocating_payload(monkeypatch, jump_table_entries, code_length):
    class PayloadReached(Exception):
        pass

    def payload_decoder(*args, **kwargs):
        raise PayloadReached

    # Exact-limit headers must get past validation. Stop before huge payloads
    # are constructed; the small-program tests below exercise real decoding.
    monkeypatch.setattr(pvm_types, "Array", payload_decoder)
    with pytest.raises(PayloadReached):
        PVMCode.from_jam_bytes(JamBytes(code_header(jump_table_entries, code_length)))


def test_small_program_still_decodes():
    blob = code_header() + b"\x00\x01"  # trap; instruction bit set.
    code = PVMCode.from_bytes_cached(blob)
    assert code.code == b"\x00"
    assert code.jump_table == []
    assert code.is_valid(0)


@pytest.mark.parametrize("header,error", OVERSIZED_HEADERS)
def test_standard_program_rejects_oversized_code_before_memory_initialization(monkeypatch, header, error):
    monkeypatch.setattr(pvm_types, "Array", fail_payload)
    monkeypatch.setattr(PVMProgram, "init_memory", fail_payload)
    # Empty ROM/heap/stack followed by the independently sized code blob.
    program = bytes(12) + len(header).to_bytes(4, "little") + header
    assert PVMProgram.from_serialized_bytes(program, b"", "oversized") is None


@pytest.mark.parametrize("header,error", OVERSIZED_HEADERS)
def test_compile_rejects_oversized_code_without_creating_module(monkeypatch, header, error):
    memory = PVMProgram.init_memory(b"", header, b"", 0, 0)
    context = RefineInvocationContext(inner_pvm_lookup={}, export_segments=[])
    monkeypatch.setattr(pvm_types, "Array", fail_payload)

    output = call(hc_compile, memory, context, [0, memory.heap_base, len(header)], None, 0, 0)

    assert output.exit_condition.reason == ExitReason.resume
    assert output.registers[7] == HostCallResult.HUH.value
    assert context.compiled_modules == {}


def call(host_fn, memory, context, inputs, *host_args, gas=10_000):
    registers = [0] * 13
    registers[7:7 + len(inputs)] = inputs
    output = InvocationMutationOutput(ExitCondition(ExitReason.resume), gas, registers.copy(), memory)
    host_fn(registers, memory, context, *host_args, output, None)
    return output


def test_expunge_reserves_compiled_handle_until_its_machine_is_removed():
    blob = code_header() + b"\x00\x01"
    memory = PVMProgram.init_memory(b"", blob + (100).to_bytes(8, 'little') + bytes(104), b"", 0, 0)
    context = RefineInvocationContext(inner_pvm_lookup={}, export_segments=[])
    compile_inputs = [0, memory.heap_base, len(blob)]

    assert call(hc_compile, memory, context, compile_inputs, None, 0, 0).registers[7] == 0
    output = call(hc_machine, memory, context, [0, 0])
    assert output.registers[7] == 0
    assert output.gas_limit == 10_000 - 1862
    assert call(hc_expunge, memory, context, [1, 0]).registers[7] == HostCallResult.OK.value
    assert call(hc_machine, memory, context, [0, 0]).registers[7] == HostCallResult.WHO.value

    assert call(hc_compile, memory, context, compile_inputs, None, 0, 0).registers[7] == 1
    output = call(hc_invoke, memory, context, [0, memory.heap_base + len(blob)])
    assert output.registers[7] == InnerPVMResult.PANIC.value
    assert context.inner_pvm_lookup[0].gas_paid is False
    assert call(hc_expunge, memory, context, [0, 0]).registers[7] == 0
    assert call(hc_compile, memory, context, compile_inputs, None, 0, 0).registers[7] == 0


def test_compile_from_historical_preimage_and_requested_length_gas_cost():
    blob = code_header() + b"\x00\x01"
    preimage_hash = b"\x01" * 32
    memory = PVMProgram.init_memory(b"", preimage_hash, b"", 0, 0)
    context = RefineInvocationContext(inner_pvm_lookup={}, export_segments=[])
    services = Mock(spec=ServicesState)
    services.service_exists.return_value = True
    services.historical_preimage_lookup.return_value = b"prefix" + blob
    inputs = [1, memory.heap_base, 1024, len(b"prefix"), 2**64 - 1]

    output = call(hc_compile, memory, context, inputs, services, 2, 3, gas=2227)
    assert output.exit_condition.reason == ExitReason.out_of_gas
    assert output.gas_limit == 0
    assert output.registers[7:12] == inputs
    assert context.compiled_modules == {}
    services.historical_preimage_lookup.assert_not_called()

    output = call(hc_compile, memory, context, inputs, services, 2, 3, gas=2228)
    assert output.registers[7] == 0
    assert output.gas_limit == 0
    assert context.compiled_modules[0].code == b"\x00"
    services.historical_preimage_lookup.assert_called_once_with(2, 3, preimage_hash)


def test_machine_and_compile_capacity_count_live_handles():
    blob = code_header() + b"\x00\x01"
    memory = PVMProgram.init_memory(b"", blob, b"", 0, 0)
    context = RefineInvocationContext(inner_pvm_lookup={}, export_segments=[])
    compile_inputs = [0, memory.heap_base, len(blob)]
    assert call(hc_compile, memory, context, compile_inputs, None, 0, 0).registers[7] == 0
    code = context.compiled_modules[0]

    for machine_id in range(63):
        assert call(hc_machine, memory, context, [0, 0]).registers[7] == machine_id
    assert call(hc_machine, memory, context, [0, 0]).registers[7] == HostCallResult.FULL.value

    assert call(hc_expunge, memory, context, [1, 0]).registers[7] == HostCallResult.OK.value
    context.compiled_modules.update((handle, code) for handle in range(1, 128))
    output = call(hc_compile, memory, context, compile_inputs, None, 0, 0)
    assert output.registers[7] == HostCallResult.FULL.value
    assert call(hc_expunge, memory, context, [1, 127]).registers[7] == HostCallResult.OK.value
    assert call(hc_compile, memory, context, compile_inputs, None, 0, 0).registers[7] == 127


def test_three_register_operand_masks_upper_nibble_and_panic_clears_gas_paid():
    instructions = bytes((Opcode.add_64.value, 0x21, 0x93, Opcode.trap.value))
    code = PVMCode(0, 0, len(instructions), [], list(instructions), [True, False, False, True])
    interpreter = PVMInterpreter(PVMProgram(code, list(range(13)), PVMMemory()))
    interpreter.reg[1] = 20
    interpreter.invoke(0, 100)

    assert instruction_registers(instructions, 0) == (1 << 1 | 1 << 2, 1 << 3)
    assert interpreter.reg[3] == 22
    assert interpreter.reg[12] == 12
    assert interpreter.get_exit_condition().reason == ExitReason.panic
    assert interpreter.gas_paid is False


def test_unknown_hostcall_sets_what_even_when_gas_is_insufficient():
    output = InvocationMutationOutput(ExitCondition(ExitReason.resume), 999, list(range(13)), None)

    hc_not_found(output, None)

    assert output.exit_condition.reason == ExitReason.out_of_gas
    assert output.gas_limit == 0
    assert output.registers == list(range(7)) + [HostCallResult.WHAT.value] + list(range(8, 13))


def _run_single_mem_op(instructions, bitmask, *, regs=None, memory=None):
    code = PVMCode(0, 0, len(instructions), [], list(instructions), bitmask)
    registers = [0] * 13 if regs is None else list(regs)
    mem = PVMMemory() if memory is None else memory
    interpreter = PVMInterpreter(PVMProgram(code, registers, mem))
    interpreter.invoke(0, 100)
    return interpreter


@pytest.mark.parametrize(
    "instructions,bitmask,addr_reg",
    [
        pytest.param(
            bytes((Opcode.store_ind_u64.value, (3 << 4) | 7, Opcode.trap.value)),
            [True, False, True],
            0xFFFFFFFFFFFFFFF9,
            id="store_ind_u64-wrap",
        ),
        pytest.param(
            bytes((Opcode.load_ind_u64.value, (3 << 4) | 7, Opcode.trap.value)),
            [True, False, True],
            0xFFFFFFFFFFFFFFF9,
            id="load_ind_u64-wrap",
        ),
        pytest.param(
            bytes((Opcode.store_ind_u32.value, (3 << 4) | 7, Opcode.trap.value)),
            [True, False, True],
            0xFFFFFFFD,
            id="store_ind_u32-wrap",
        ),
        pytest.param(
            bytes((Opcode.load_ind_u16.value, (3 << 4) | 7, Opcode.trap.value)),
            [True, False, True],
            0xFFFFFFFF,
            id="load_ind_u16-wrap",
        ),
        pytest.param(
            bytes((Opcode.store_u64.value, 7, 0xF9, Opcode.trap.value)),
            [True, False, False, True],
            0,
            id="store_u64-wrap",
        ),
        pytest.param(
            bytes((Opcode.load_u64.value, 7, 0xF9, Opcode.trap.value)),
            [True, False, False, True],
            0,
            id="load_u64-wrap",
        ),
    ],
)
def test_memory_wraparound_faults_on_unmapped_top_page(instructions, bitmask, addr_reg):
    regs = [0] * 13
    regs[3] = addr_reg
    regs[7] = 0x1122334455667788
    interpreter = _run_single_mem_op(instructions, bitmask, regs=regs)

    exit_condition = interpreter.get_exit_condition()
    assert exit_condition.reason == ExitReason.page_fault
    assert exit_condition.value == 0xFFFFF000
    assert int(interpreter.pc) == 0
    assert interpreter.gas_paid is True
    assert int(interpreter.reg[7]) == 0x1122334455667788


def test_memory_wraparound_readonly_top_page_faults_on_write_and_panics_on_read():
    ro_memory_write = PVMMemory()
    ro_memory_write.add_segment(0xFFFFF000, PVM_PAGE_SIZE, MEM_R, b"\xAA" * PVM_PAGE_SIZE)
    regs = [0] * 13
    regs[3] = 0xFFFFFFFFFFFFFFF9
    regs[7] = 0x1122334455667788

    write_vm = _run_single_mem_op(
        bytes((Opcode.store_ind_u64.value, (3 << 4) | 7, Opcode.trap.value)),
        [True, False, True],
        regs=regs,
        memory=ro_memory_write,
    )
    write_exit = write_vm.get_exit_condition()
    assert write_exit.reason == ExitReason.page_fault
    assert write_exit.value == 0xFFFFF000
    assert int(write_vm.pc) == 0
    assert write_vm.gas_paid is True

    ro_memory_read = PVMMemory()
    ro_memory_read.add_segment(0xFFFFF000, PVM_PAGE_SIZE, MEM_R, b"\xAA" * PVM_PAGE_SIZE)
    read_vm = _run_single_mem_op(
        bytes((Opcode.load_ind_u64.value, (3 << 4) | 7, Opcode.trap.value)),
        [True, False, True],
        regs=regs,
        memory=ro_memory_read,
    )
    assert read_vm.get_exit_condition().reason == ExitReason.panic
    assert read_vm.gas_paid is False
    assert int(read_vm.reg[7]) == 0x1122334455667788


def test_memory_wraparound_writable_top_page_panics_atomically_without_partial_write():
    sentinel = b"\x5A" * PVM_PAGE_SIZE
    memory = PVMMemory()
    memory.add_segment(0xFFFFF000, PVM_PAGE_SIZE, MEM_W, sentinel)
    regs = [0] * 13
    regs[3] = 0xFFFFFFFFFFFFFFF9
    regs[7] = 0x1122334455667788

    write_vm = _run_single_mem_op(
        bytes((Opcode.store_ind_u64.value, (3 << 4) | 7, Opcode.trap.value)),
        [True, False, True],
        regs=regs,
        memory=memory,
    )
    assert write_vm.get_exit_condition().reason == ExitReason.panic
    assert write_vm.gas_paid is False
    assert memory.read_bytes(0xFFFFFFF9, 7) == b"\x5A" * 7

    read_vm = _run_single_mem_op(
        bytes((Opcode.load_ind_u64.value, (3 << 4) | 7, Opcode.trap.value)),
        [True, False, True],
        regs=regs,
        memory=memory,
    )
    assert read_vm.get_exit_condition().reason == ExitReason.panic
    assert read_vm.gas_paid is False
    assert int(read_vm.reg[7]) == 0x1122334455667788


def test_memory_low_guard_crossing_into_mapped_page_still_panics_atomically():
    memory = PVMMemory()
    memory.add_segment(0x10000, PVM_PAGE_SIZE, MEM_W, b"\xCC" * PVM_PAGE_SIZE)
    regs = [0] * 13
    regs[3] = 0xFFFC
    regs[7] = 0x1122334455667788

    write_vm = _run_single_mem_op(
        bytes((Opcode.store_ind_u64.value, (3 << 4) | 7, Opcode.trap.value)),
        [True, False, True],
        regs=regs,
        memory=memory,
    )
    assert write_vm.get_exit_condition().reason == ExitReason.panic
    assert write_vm.gas_paid is False
    assert memory.read_bytes(0x10000, 4) == b"\xCC" * 4

    read_vm = _run_single_mem_op(
        bytes((Opcode.load_ind_u64.value, (3 << 4) | 7, Opcode.trap.value)),
        [True, False, True],
        regs=regs,
        memory=memory,
    )
    assert read_vm.get_exit_condition().reason == ExitReason.panic
    assert read_vm.gas_paid is False
    assert int(read_vm.reg[7]) == 0x1122334455667788


def test_memory_top_page_non_wrapping_end_at_2_32_succeeds():
    memory = PVMMemory()
    memory.add_segment(0xFFFFF000, PVM_PAGE_SIZE, MEM_W, bytes(PVM_PAGE_SIZE))
    regs = [0] * 13
    regs[3] = 0xFFFFFFF8
    regs[7] = 0x0102030405060708

    # store_ind_u64 [r3], r7; load_ind_u64 r8, [r3]; trap
    instructions = bytes((
        Opcode.store_ind_u64.value, (3 << 4) | 7,
        Opcode.load_ind_u64.value, (3 << 4) | 8,
        Opcode.trap.value,
    ))
    bitmask = [True, False, True, False, True]
    interpreter = _run_single_mem_op(instructions, bitmask, regs=regs, memory=memory)

    assert interpreter.get_exit_condition().reason == ExitReason.panic
    assert int(interpreter.pc) == 4
    assert int(interpreter.reg[8]) == 0x0102030405060708
    assert memory.read_bytes(0xFFFFFFF8, 8) == (0x0102030405060708).to_bytes(8, "little")


@pytest.mark.parametrize(
    "address,length,padding,mapped_page",
    [
        pytest.param(np.uint64(0x10010), np.uint64(0xFFFFFFFFFFFFFFF8), None, 0x10000, id="same-page-wrap-mapped"),
        pytest.param(np.uint64(0x10010), np.uint64(0xFFFFFFFFFFFFFFF8), 64, 0x10000, id="same-page-wrap-padded"),
        pytest.param(np.uint64(0x10000), np.uint64(0xFFFFFFFFFFFF0005), None, None, id="multipage-wrap-unmapped"),
        pytest.param(np.uint64(0x10000), np.uint64(0xFFFFFFFFFFFF0000), None, 0x10000, id="exact-u64-wrap-to-zero"),
        pytest.param(np.uint64(0xFFFFF000), np.uint64(0x2000), None, 0xFFFFF000, id="top-page-past-2-32"),
    ],
)
def test_read_bytes_uint64_length_overflow_raises_without_warning(address, length, padding, mapped_page):
    memory = PVMMemory()
    if mapped_page is not None:
        memory.add_segment(mapped_page, PVM_PAGE_SIZE, MEM_R, b"\xAB" * PVM_PAGE_SIZE)

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        with pytest.raises(PVMMemoryError):
            memory.read_bytes(address, length, padding=padding)


def test_write_bytes_overflow_past_2_32_raises_atomically():
    memory = PVMMemory()
    memory.add_segment(0xFFFFF000, PVM_PAGE_SIZE, MEM_W, b"\x5A" * PVM_PAGE_SIZE)

    with pytest.raises(PVMMemoryError):
        memory.write_bytes(0xFFFFF000, b"\x11" * (PVM_PAGE_SIZE + 1))

    assert memory.read_bytes(0xFFFFF000, 16) == b"\x5A" * 16


def test_read_bytes_zero_length_with_high_address_matches_is_accessible():
    memory = PVMMemory()
    high_addr = np.uint64(0xFFFFFFFFFFFFFFFF)
    zero_len = np.uint64(0)

    assert memory.is_accessible(high_addr, zero_len, MEM_R) is True
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        assert memory.read_bytes(high_addr, zero_len) == b""
        assert memory.read_bytes(high_addr, zero_len, padding=16) == bytes(16)


def test_halt_get_exit_condition_with_wrapping_uint64_length_emits_no_warning():
    memory = PVMMemory()
    memory.add_segment(0x10000, PVM_PAGE_SIZE, MEM_R, b"hello" + bytes(PVM_PAGE_SIZE - 5))

    # jump_ind r0 + 0 (r0 = 0xFFFF0000 halts per GP A.22)
    instructions = bytes((Opcode.jump_ind.value, 0, Opcode.trap.value))
    bitmask = [True, False, True]

    regs_overflow = [0] * 13
    regs_overflow[0] = 0xFFFF0000
    regs_overflow[7] = 0x10010
    regs_overflow[8] = 0xFFFFFFFFFFFFFFF8
    vm_overflow = _run_single_mem_op(instructions, bitmask, regs=regs_overflow, memory=memory)

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        exit_overflow = vm_overflow.get_exit_condition()
    assert exit_overflow.reason == ExitReason.halt
    assert exit_overflow.value == b""

    regs_ok = [0] * 13
    regs_ok[0] = 0xFFFF0000
    regs_ok[7] = 0x10000
    regs_ok[8] = 5
    vm_ok = _run_single_mem_op(instructions, bitmask, regs=regs_ok, memory=memory)

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        exit_ok = vm_ok.get_exit_condition()
    assert exit_ok.reason == ExitReason.halt
    assert exit_ok.value == b"hello"


@pytest.mark.parametrize("divisor", [0, 1 << 32, 1 << 40, 1 << 63])
def test_div_u_32_zero_low_32_bits_returns_u64_max(divisor):
    # GP-0.8.1-section:A.5.13: div_u_32 r3, r1, r2; jump_ind r0
    instructions = bytes((Opcode.div_u_32.value, (2 << 4) | 1, 3, Opcode.jump_ind.value, 0))
    bitmask = [True, False, False, True, False]
    regs = [0] * 13
    regs[0] = 0xFFFF0000
    regs[1] = 7
    regs[2] = divisor

    vm = _run_single_mem_op(instructions, bitmask, regs=regs)

    assert vm.get_exit_condition().reason == ExitReason.halt
    assert int(vm.reg[3]) == (1 << 64) - 1


def test_div_u_32_ignores_upper_32_bits_and_sign_extends():
    # GP-0.8.1-section:A.5.13: div_u_32 r3, r1, r2; jump_ind r0
    instructions = bytes((Opcode.div_u_32.value, (2 << 4) | 1, 3, Opcode.jump_ind.value, 0))
    bitmask = [True, False, False, True, False]
    regs = [0] * 13
    regs[0] = 0xFFFF0000
    regs[1] = (1 << 40) | 0x80000000
    regs[2] = (1 << 32) | 1

    vm = _run_single_mem_op(instructions, bitmask, regs=regs)

    assert vm.get_exit_condition().reason == ExitReason.halt
    assert int(vm.reg[3]) == 0xFFFFFFFF80000000


@pytest.mark.parametrize("value,expected", [
    (0, 32),
    (1 << 32, 32),
    (1 << 40, 32),
    (1 << 63, 32),
    ((1 << 40) | (1 << 5), 5),
])
def test_trailing_zero_bits_32_truncates_to_low_32_bits(value, expected):
    # GP-0.8.1-section:A.5.9: trailing_zero_bits_32 r3, r2; jump_ind r0
    instructions = bytes((Opcode.trailing_zero_bits_32.value, (2 << 4) | 3, Opcode.jump_ind.value, 0))
    bitmask = [True, False, True, False]
    regs = [0] * 13
    regs[0] = 0xFFFF0000
    regs[2] = value

    vm = _run_single_mem_op(instructions, bitmask, regs=regs)

    assert vm.get_exit_condition().reason == ExitReason.halt
    assert int(vm.reg[3]) == expected


@pytest.mark.parametrize("prefix_count", [1, 2])
@pytest.mark.parametrize("use_load_imm", [False, True])
def test_djump_negative_one_and_two_byte_offsets_loop_until_oog(prefix_count, use_load_imm):
    # GP-0.8.1-eq:A.22: relative jump distances of -1 and -2 must not collide
    # with halt (-1) or panic (-2) sentinels in Numba's djump helper.
    prefix = [Opcode.fallthrough.value] * prefix_count
    if use_load_imm:
        # load_imm_jump_ind r1, r0, v_x=42, v_y=0 (reg_byte=(0<<4)|1, lx=1, vx=42)
        tail = [Opcode.load_imm_jump_ind.value, 1, 1, 42]
        tail_mask = [True, False, False, False]
    else:
        # jump_ind r0 + 0
        tail = [Opcode.jump_ind.value, 0]
        tail_mask = [True, False]

    instructions = bytes(prefix + tail)
    bitmask = [True] * prefix_count + tail_mask
    blob = (
        code_header(jump_table_entries=1, code_length=len(instructions), entry_width=1)
        + bytes((0,))
        + instructions
        + bytes((sum(1 << i for i, bit in enumerate(bitmask) if bit),))
    )
    code = PVMCode.from_jam_bytes(JamBytes(blob))
    regs = [0] * 13
    regs[0] = 2  # jump_table[0] == 0

    vm = PVMInterpreter(PVMProgram(code, regs, PVMMemory()))
    vm.invoke(0, 100)

    assert vm.get_exit_condition().reason == ExitReason.out_of_gas
    assert int(vm.pc) == prefix_count
    if use_load_imm:
        assert int(vm.reg[1]) == 42


def test_jump_table_accepts_unsigned_4_byte_entries_above_i32_max():
    # GP-0.8.1-eq:A.2: jump-table entries are unsigned 32-bit integers (z <= 4).
    instructions = bytes((Opcode.jump_ind.value, 0))
    bitmask_byte = bytes((0b01,))
    blob = (
        code_header(jump_table_entries=2, code_length=len(instructions), entry_width=4)
        + (0x80000000).to_bytes(4, "little")
        + (0xFFFFFFFF).to_bytes(4, "little")
        + instructions
        + bitmask_byte
    )
    code = PVMCode.from_jam_bytes(JamBytes(blob))

    # Unused high-bit entries must not break initialization or halt.
    regs_halt = [0] * 13
    regs_halt[0] = 0xFFFF0000
    vm_halt = PVMInterpreter(PVMProgram(code, regs_halt, PVMMemory()))
    vm_halt.invoke(0, 100)
    assert vm_halt.get_exit_condition().reason == ExitReason.halt

    # Jumping to an out-of-range high-bit target must panic cleanly.
    for target_index in (2, 4):
        regs_panic = [0] * 13
        regs_panic[0] = target_index
        vm_panic = PVMInterpreter(PVMProgram(code, regs_panic, PVMMemory()))
        vm_panic.invoke(0, 100)
        assert vm_panic.get_exit_condition().reason == ExitReason.panic


def test_load_imm_jump_ind_clamps_both_register_operands():
    # GP-0.8.1-section:A.5.12: r_a = min(12, 15) = 12, r_b = min(12, 15) = 12.
    # Reads w_b = r12 (0xFFFF0000 -> halt) before storing v_x = 42 into r12.
    instructions = bytes((Opcode.load_imm_jump_ind.value, 0xFF, 0x01, 42))
    bitmask = [True, False, False, False]
    regs = list(range(13))
    regs[12] = 0xFFFF0000

    vm = _run_single_mem_op(instructions, bitmask, regs=regs)

    assert vm.get_exit_condition().reason == ExitReason.halt
    assert int(vm.reg[12]) == 42


@pytest.mark.parametrize(
    "opcode,val,shift,expected",
    [
        pytest.param(Opcode.rot_r_64_imm, 0x0123456789ABCDEF, 0, 0x0123456789ABCDEF, id="rot_r_64_imm-0"),
        pytest.param(Opcode.rot_r_64_imm, 0x0123456789ABCDEF, 64, 0x0123456789ABCDEF, id="rot_r_64_imm-64"),
        pytest.param(Opcode.rot_r_64_imm, 0x0123456789ABCDEF, 68, 0xF0123456789ABCDE, id="rot_r_64_imm-68"),
        pytest.param(Opcode.rot_r_64_imm, 0x0123456789ABCDEF, 0xFF, 0x02468ACF13579BDE, id="rot_r_64_imm-neg1"),
        pytest.param(Opcode.rot_r_32_imm, 0x12345678, 0, 0x12345678, id="rot_r_32_imm-0"),
        pytest.param(Opcode.rot_r_32_imm, 0x89ABCDEF, 32, 0xFFFFFFFF89ABCDEF, id="rot_r_32_imm-32"),
        pytest.param(Opcode.rot_r_32_imm, 0x01234567, 36, 0x70123456, id="rot_r_32_imm-36"),
        pytest.param(Opcode.rot_r_32_imm, 0x89ABCDEF, 0xFF, 0x13579BDF, id="rot_r_32_imm-neg1"),
    ],
)
def test_rotate_imm_edge_shift_counts(opcode, val, shift, expected):
    # GP-0.8.1-section:A.5.10: r1 = rotate(r2, v_x); jump_ind r0
    instructions = bytes((opcode.value, (2 << 4) | 1, shift, Opcode.jump_ind.value, 0))
    bitmask = [True, False, False, True, False]
    regs = [0] * 13
    regs[0] = 0xFFFF0000
    regs[2] = val

    vm = _run_single_mem_op(instructions, bitmask, regs=regs)

    assert vm.get_exit_condition().reason == ExitReason.halt
    assert int(vm.reg[1]) == expected


@pytest.mark.parametrize(
    "opcode,imm_byte,shift_reg,expected",
    [
        pytest.param(Opcode.rot_r_64_imm_alt, 0x01, 0, 1, id="rot_r_64_imm_alt-0"),
        pytest.param(Opcode.rot_r_64_imm_alt, 0x01, 64, 1, id="rot_r_64_imm_alt-64"),
        pytest.param(Opcode.rot_r_64_imm_alt, 0x01, 65, 1 << 63, id="rot_r_64_imm_alt-65"),
        pytest.param(Opcode.rot_r_32_imm_alt, 0x01, 0, 1, id="rot_r_32_imm_alt-0"),
        pytest.param(Opcode.rot_r_32_imm_alt, 0x01, 32, 1, id="rot_r_32_imm_alt-32"),
        pytest.param(Opcode.rot_r_32_imm_alt, 0x01, 33, 0xFFFFFFFF80000000, id="rot_r_32_imm_alt-33"),
    ],
)
def test_rotate_imm_alt_edge_shift_counts(opcode, imm_byte, shift_reg, expected):
    # GP-0.8.1-section:A.5.10: r1 = rotate(v_x, r2); jump_ind r0
    instructions = bytes((opcode.value, (2 << 4) | 1, imm_byte, Opcode.jump_ind.value, 0))
    bitmask = [True, False, False, True, False]
    regs = [0] * 13
    regs[0] = 0xFFFF0000
    regs[2] = shift_reg

    vm = _run_single_mem_op(instructions, bitmask, regs=regs)

    assert vm.get_exit_condition().reason == ExitReason.halt
    assert int(vm.reg[1]) == expected


@pytest.mark.parametrize(
    "opcode,val,shift,expected",
    [
        pytest.param(Opcode.rot_l_64, 0x0123456789ABCDEF, 0, 0x0123456789ABCDEF, id="rot_l_64-0"),
        pytest.param(Opcode.rot_l_64, 0x0123456789ABCDEF, 64, 0x0123456789ABCDEF, id="rot_l_64-64"),
        pytest.param(Opcode.rot_l_64, 0x0123456789ABCDEF, 68, 0x123456789ABCDEF0, id="rot_l_64-68"),
        pytest.param(Opcode.rot_r_64, 0x0123456789ABCDEF, 0, 0x0123456789ABCDEF, id="rot_r_64-0"),
        pytest.param(Opcode.rot_r_64, 0x0123456789ABCDEF, 64, 0x0123456789ABCDEF, id="rot_r_64-64"),
        pytest.param(Opcode.rot_r_64, 0x0123456789ABCDEF, 68, 0xF0123456789ABCDE, id="rot_r_64-68"),
        pytest.param(Opcode.rot_l_32, 0x01234567, 0, 0x01234567, id="rot_l_32-0"),
        pytest.param(Opcode.rot_l_32, 0x89ABCDEF, 32, 0xFFFFFFFF89ABCDEF, id="rot_l_32-32"),
        pytest.param(Opcode.rot_l_32, 0x01234567, 36, 0x12345670, id="rot_l_32-36"),
        pytest.param(Opcode.rot_r_32, 0x01234567, 0, 0x01234567, id="rot_r_32-0"),
        pytest.param(Opcode.rot_r_32, 0x89ABCDEF, 32, 0xFFFFFFFF89ABCDEF, id="rot_r_32-32"),
        pytest.param(Opcode.rot_r_32, 0x01234567, 36, 0x70123456, id="rot_r_32-36"),
    ],
)
def test_rotate_reg_edge_shift_counts(opcode, val, shift, expected):
    # GP-0.8.1-section:A.5.13: r3 = rotate(r1, r2); jump_ind r0
    instructions = bytes((opcode.value, (2 << 4) | 1, 3, Opcode.jump_ind.value, 0))
    bitmask = [True, False, False, True, False]
    regs = [0] * 13
    regs[0] = 0xFFFF0000
    regs[1] = val
    regs[2] = shift

    vm = _run_single_mem_op(instructions, bitmask, regs=regs)

    assert vm.get_exit_condition().reason == ExitReason.halt
    assert int(vm.reg[3]) == expected
