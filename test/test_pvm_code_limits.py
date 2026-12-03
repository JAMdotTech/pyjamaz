from unittest.mock import Mock

import pytest

from jamcodec.base import JamBytes
from jamcodec.types import VarInt64

from pyjamaz.hostcalls.constants import HostCallResult, InnerPVMResult
from pyjamaz.hostcalls.general import hc_not_found
from pyjamaz.hostcalls.models import RefineInvocationContext
from pyjamaz.hostcalls.refine import hc_compile, hc_expunge, hc_invoke, hc_machine
from pyjamaz.models.state import ServicesState
from pyjamaz.pvm import PVMInterpreter, PVMMemory, types as pvm_types
from pyjamaz.pvm.constants import ExitCondition, ExitReason, Opcode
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
