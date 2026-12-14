from pyjamaz.pvm.basic_block import decode_instructions
from pyjamaz.pvm.constants import TERMINATION_OPCODES
"""
An optimized PVM interpreter using Numba JIT compiler for the main loop & functions.
"""
#import ctypes
#import time as _pytime

import numpy as np
import numpy.typing as npt

from numba import njit, types
from numba.typed import Dict, List
from numba import uint8, uint32, int32, uint64, int64, boolean

from pyjamaz.graypaper_constants import PVM_DYNAMIC_ALIGNMENT_FACTOR
from pyjamaz.pvm.exceptions import PVMMemoryError, PanicError

from pyjamaz.pvm.interpreters.numba.const import NUMBA_CACHE, STATE_STATUS, STATE_PC, STATE_GAS, STATE_INST_NR, \
    STATE_EXIT_VALUE, \
    STATE_SKIP_LEN, STATE_ERROR, STATE_CURRENT_BLOCK_START, PVM_PAGE_SIZE, PVM_PAGE_SHIFT, EXIT_RESUME, EXIT_PANIC, \
    ERROR_PANIC_TRAP, \
    EXIT_HOST_HALT, ERROR_NONE, ERROR_MEMORY_FAULT, EXIT_PAGE_FAULT, EXIT_HALT, ERROR_PANIC_INVALID_DJUMP, \
    ERROR_PANIC_INVALID_BRANCH, MEM_READABLE, MEM_WRITABLE, ERROR_PANIC_INVALID_PC, ERROR_INVALID_OPCODE, OUT_OF_GAS, \
    HC_GAS
from pyjamaz.pvm.interpreters.numba.defs import U8, U32, U64, I32, I64, u8_array_list, u64_array_list, U32_MASK, pvm_X_jit, \
    read_uint_jit, mem_write_jit, mem_read_jit, pvm_Z_jit, U64_MASK, count_leading_zeroes_jit, \
    count_trailing_zeroes_jit, pvm_Z_inv_jit, reverse_bytes_jit, rori64_jit, rori32_jit, pvm_rtz_div_jit, pvm_smod_jit, \
    imul64wide_jit, smul_u64wide_jit, umul64wide_jit, roli64_jit, roli32_jit, ACL_PAGES_PER_BITMAP
from pyjamaz.pvm.constants import (
    ExitReason, OpcodeScheme,

    op_trap, op_fallthrough, op_unlikely, op_ecalli, op_load_imm_64, op_store_imm_u8, op_store_imm_u16,
    op_store_imm_u32, op_store_imm_u64, op_jump, op_jump_ind, op_load_imm, op_load_u8,
    op_load_i8, op_load_u16, op_load_i16, op_load_u32, op_load_i32, op_load_u64,
    op_store_u8, op_store_u16, op_store_u32, op_store_u64, op_store_imm_ind_u8,
    op_store_imm_ind_u16, op_store_imm_ind_u32, op_store_imm_ind_u64, op_load_imm_jump,
    op_branch_eq_imm, op_branch_ne_imm, op_branch_lt_u_imm, op_branch_le_u_imm,
    op_branch_ge_u_imm, op_branch_gt_u_imm, op_branch_lt_s_imm, op_branch_le_s_imm,
    op_branch_ge_s_imm, op_branch_gt_s_imm, op_move_reg, op_count_set_bits_64,
    op_count_set_bits_32, op_leading_zero_bits_64, op_leading_zero_bits_32,
    op_trailing_zero_bits_64, op_trailing_zero_bits_32, op_sign_extend_8, op_sign_extend_16,
    op_zero_extend_16, op_reverse_bytes, op_store_ind_u8, op_store_ind_u16,
    op_store_ind_u32, op_store_ind_u64, op_load_ind_u8, op_load_ind_i8, op_load_ind_u16,
    op_load_ind_i16, op_load_ind_u32, op_load_ind_i32, op_load_ind_u64, op_add_imm_32,
    op_and_imm, op_xor_imm, op_or_imm, op_mul_imm_32, op_set_lt_u_imm, op_set_lt_s_imm,
    op_shlo_l_imm_32, op_shlo_r_imm_32, op_shar_r_imm_32, op_neg_add_imm_32,
    op_set_gt_u_imm, op_set_gt_s_imm, op_shlo_l_imm_alt_32, op_shlo_r_imm_alt_32,
    op_shar_r_imm_alt_32, op_cmov_iz_imm, op_cmov_nz_imm, op_add_imm_64, op_mul_imm_64,
    op_shlo_l_imm_64, op_shlo_r_imm_64, op_shar_r_imm_64, op_neg_add_imm_64,
    op_shlo_l_imm_alt_64, op_shlo_r_imm_alt_64, op_shar_r_imm_alt_64, op_rot_r_64_imm,
    op_rot_r_64_imm_alt, op_rot_r_32_imm, op_rot_r_32_imm_alt, op_branch_eq, op_branch_ne,
    op_branch_lt_u, op_branch_lt_s, op_branch_ge_u, op_branch_ge_s, op_load_imm_jump_ind,
    op_add_32, op_sub_32, op_mul_32, op_div_u_32, op_div_s_32, op_rem_u_32, op_rem_s_32,
    op_shlo_l_32, op_shlo_r_32, op_shar_r_32, op_add_64, op_sub_64, op_mul_64,
    op_div_u_64, op_div_s_64, op_rem_u_64, op_rem_s_64, op_shlo_l_64, op_shlo_r_64,
    op_shar_r_64, op_and, op_xor, op_or, op_mul_upper_s_s, op_mul_upper_u_u,
    op_mul_upper_s_u, op_set_lt_u, op_set_lt_s, op_cmov_iz, op_cmov_nz, op_rot_l_64,
    op_rot_l_32, op_rot_r_64, op_rot_r_32, op_and_inv, op_or_inv, op_xnor, op_max,
    op_max_u, op_min, op_min_u, MEM_R, MEM_W,

    inst_none, inst_imm, inst_reg_ext_imm, inst_imm_imm, inst_offset, inst_reg_imm,
    inst_reg_imm_imm, inst_reg_imm_offset, inst_reg_reg, inst_reg_reg_imm,
    inst_reg_reg_offset, inst_reg_reg_imm_imm, inst_reg_reg_reg, MemOps, ExitCondition, OpcodeNames
)

from pyjamaz.pvm.types import PVMProgram, page_size, validate_pvm_gas
from pyjamaz.pvm.interpreters.numba.memory_section import MemorySection
from pyjamaz.pvm.interpreters.numba.memory import PVMMemory
from pyjamaz.pvm.basic_block import detect_basic_blocks
from pyjamaz.pvm.gas_model import GasModel

_CODE_METADATA_CACHE: dict[int, dict] = {}
_CODE_METADATA_CACHE_LIMIT = 64


@njit(int32(int32[::1], int32), cache=NUMBA_CACHE)
def get_block_index_jit(block_starts_sorted: npt.NDArray[np.int32], pc: I32) -> I32:
    """Find the containing block's index for both its start and gas cost."""
    n = len(block_starts_sorted)
    if n == 0:
        return I32(-1)

    # Binary search for the largest block_start <= pc
    lo = I32(0)
    hi = I32(n)
    while lo < hi:
        mid = (lo + hi) // 2
        if block_starts_sorted[mid] <= pc:
            lo = mid + 1
        else:
            hi = mid

    # -1 when no block starts at or before pc.
    return I32(lo - 1)


TERMINATORS = tuple(TERMINATION_OPCODES)

@njit(uint32(
    uint64[::1],  # reg
    uint64[::1],  # registers_out
    int64[::1],   # state_out
    int64,        # status
    int64,        # pc
    uint64,       # gas
    int64,        # inst_nr
    int64,        # exit_value
    uint32,       # skip_len
    uint32,       # error_code
    int32         # current_block_start
), cache=NUMBA_CACHE)
def sync_state_and_return(
        reg:List[U64],
        registers_out:List[U64],
        state_out:List[U64],
        status:I64,
        pc:I64,
        gas:U64,
        inst_nr:I64,
        exit_value:I64,
        skip_len:U32,
        error_code:U32,
        current_block_start:I32) -> U32:

    for i in range(len(reg)):
        registers_out[i] = reg[i]
    state_out[STATE_STATUS] = I64(status)
    state_out[STATE_PC] = I64(pc)
    state_out[STATE_GAS] = I64(gas)
    state_out[STATE_INST_NR] = I64(inst_nr)
    state_out[STATE_EXIT_VALUE] = I64(exit_value)
    state_out[STATE_SKIP_LEN] = I64(skip_len)
    state_out[STATE_ERROR] = I64(error_code)
    state_out[STATE_CURRENT_BLOCK_START] = I64(current_block_start)
    return error_code


# Note: uncomment for memory debugging:

# @njit(uint64(uint64), cache=NUMBA_CACHE)
# def _fmix64_jit(x: U64) -> U64:
#     # Finalization mix (from MurmurHash3)
#     x ^= x >> U64(33)
#     x *= U64(0xff51afd7ed558ccd)
#     x ^= x >> U64(33)
#     x *= U64(0xc4ceb9fe1a85ec53)
#     x ^= x >> U64(33)
#     return x

#
# @njit(uint64(uint8[::1]), cache=NUMBA_CACHE)
# def hash_memory_segment(section_array) -> U64:
#     """
#     Hash the memory segment with FNV-1a 64-bit, then fmix.
#     """
#     n = len(section_array)
#     if n == 0:
#         return U64(0)
#
#     h = U64(1469598103934665603)  # FNV-1a offset basis (64-bit)
#     prime = U64(10995628211)  # FNV-1a prime (64-bit)
#
#     # Process all bytes (rely on 64-bit wraparound; no modulo)
#     for i in range(n):
#         h ^= U64(section_array[i])
#         h *= prime
#
#     return _fmix64_jit(h)
#
#
# @njit(uint64(u8_array_list, int32), cache=NUMBA_CACHE)
# def get_memory_hash(section_arrays, seg_idx: I32):
#     segment_hash = U64(0)
#     if seg_idx >= 0 and seg_idx < len(section_arrays):
#         segment_hash = hash_memory_segment(section_arrays[seg_idx])
#     return segment_hash


@njit(types.Tuple((uint64, int64))(
    uint64,
    uint64,
    uint64,
    int64,
    u8_array_list,
    uint64[::1],
    u64_array_list
), cache=NUMBA_CACHE)
def sbrk_jit(
        size: U64,
        current_heap_ptr: U64,
        next_section_start: U64,
        mem_writable: I64,
        section_arrays,
        section_starts,
        acl_bitmaps) -> (U64, I64):

    if size == 0:
        return current_heap_ptr, I64(0)

    new_heap_ptr = current_heap_ptr + size
    if new_heap_ptr >= next_section_start:
        return U64(0), I64(0)  # Allocation failed - would overlap next section

    # Calculate page boundaries (match PVMMemory.page_size semantics: ceil to page size)
    next_page_boundary = ((current_heap_ptr + PVM_PAGE_SIZE - 1) >> PVM_PAGE_SHIFT) << PVM_PAGE_SHIFT

    grew_bytes = I64(0)
    if new_heap_ptr > next_page_boundary:
        new_heap_end = ((new_heap_ptr + PVM_PAGE_SIZE - 1) >> PVM_PAGE_SHIFT) << PVM_PAGE_SHIFT
        growth = new_heap_end - next_page_boundary

        heap_arr = section_arrays[1]
        base_start = section_starts[1]
        desired_len = int(new_heap_end - base_start)
        capacity = len(heap_arr)

        # Note: heap storage is expected to be pre-mapped to the max dynamic range
        if desired_len > capacity:
            return U64(0), I64(0)

        grew_bytes = I64(growth)
        current_len = int(current_heap_ptr - base_start)
        if desired_len > current_len:
            heap_arr[current_len:desired_len] = 0

        # Ensure ACL bitmaps cover and enable the newly allocated pages
        acl_array = acl_bitmaps[1]
        bitmap_count = len(acl_array)
        prev_page_count = int((next_page_boundary - base_start) // PVM_PAGE_SIZE)
        new_page_count = desired_len // PVM_PAGE_SIZE
        bitmaps_required = -(-new_page_count // ACL_PAGES_PER_BITMAP)

        if bitmaps_required > bitmap_count:
            extended = np.zeros(bitmaps_required, dtype=np.uint64)
            if bitmap_count > 0:
                extended[:bitmap_count] = acl_array
            acl_array = extended
            acl_bitmaps[1] = acl_array
        else:
            acl_array = acl_bitmaps[1]

        if new_page_count > prev_page_count and len(acl_array) > 0:
            pages_to_enable = new_page_count - prev_page_count
            perm = int(mem_writable)
            if perm == MEM_WRITABLE:
                required_bits = 0b11
            elif perm == MEM_READABLE:
                required_bits = 0b01
            else:
                required_bits = 0

            if required_bits != 0:
                for page in range(prev_page_count, prev_page_count + pages_to_enable):
                    bitmap_idx = page // ACL_PAGES_PER_BITMAP
                    shift = (ACL_PAGES_PER_BITMAP - 1 - (page % ACL_PAGES_PER_BITMAP)) * 2
                    mask = np.uint64(0b11 << shift)
                    bits = np.uint64(required_bits << shift)
                    acl_array[bitmap_idx] = np.uint64((acl_array[bitmap_idx] & ~mask) | bits)

    return new_heap_ptr, grew_bytes


@njit(int32(uint32, int64, boolean, uint8[::1], int64), cache=NUMBA_CACHE)
def branch_jit(pc, offset, condition, basic_block_start_mask, fallthrough):
    target = int(pc) + offset
    if not (0 <= target < len(basic_block_start_mask) and basic_block_start_mask[target]):
        return I32(-1)
    if fallthrough >= 0 and not (fallthrough < len(basic_block_start_mask) and basic_block_start_mask[fallthrough]):
        return I32(-1)
    return I32(1) if condition else I32(0)


@njit(types.Tuple((int32, int64))(uint32, uint32[::1], uint32, uint8[::1]), cache=NUMBA_CACHE)
def djump_jit(a: U32, jump_table, pc: U32, basic_block_start_mask):
    """GP-0.8.1-eq:A.22 (djump) | Resolve an indirect jump target.

    Return ``(-1, 0)`` for halt (``a == 2^32 - 2^16``), ``(-2, 0)`` for an
    invalid target (panic), or ``(0, target_pc - pc)`` for a valid jump to a
    basic-block start. Uses unsigned 32-bit jump-table entries (GP-0.8.1-eq:A.2)
    and returns status separately so negative relative jump distances of ``-1``
    or ``-2`` never collide with halt or panic sentinels.
    """
    halt_value = U32(0xFFFF0000)
    if a == halt_value:
        return I32(-1), I64(0)

    if (a == 0 or
        U64(a) > U64(len(jump_table)) * U64(PVM_DYNAMIC_ALIGNMENT_FACTOR) or
        a % PVM_DYNAMIC_ALIGNMENT_FACTOR != 0
    ):
        return I32(-2), I64(0)

    jump_idx = int(a // PVM_DYNAMIC_ALIGNMENT_FACTOR) - 1
    if jump_idx < 0 or jump_idx >= len(jump_table):
        return I32(-2), I64(0)

    target_pc = jump_table[jump_idx]

    tpi = int(target_pc)
    if not (0 <= tpi < len(basic_block_start_mask) and basic_block_start_mask[tpi] != 0):
        return I32(-2), I64(0)

    return I32(0), I64(tpi) - I64(pc)


@njit(
    types.void(
        types.ListType(types.unicode_type),  # opcode_names list
        int64[::1],               # local_state
        uint64[::1],              # regs
        types.optional(u8_array_list),    # mem
        types.optional(uint64[::1]),      # mem_starts
        types.optional(uint64[::1])       # mem_ends
    ),
    cache=NUMBA_CACHE
)
def log(opcode_names, local_state, regs, mem, mem_starts, mem_ends):
    inst_nr = int(local_state[0])
    opcode = int(local_state[1])
    pc = int(local_state[2])
    gas = U64(local_state[3])
    start_time = float(local_state[4])

    if len(opcode_names) == 0:
        return

    # Use array indexing for opcode name lookup
    if opcode >= 0 and opcode < len(opcode_names):
        name = opcode_names[opcode]
    else:
        name = "UNKNOWN"
    #
    mem_info = ""
    # # if mem is not None and len(mem) >= 2:
    # #     if mem_starts is not None and mem_ends is not None:
    # #         # Compute effective lengths based on section bounds so hash reflects sbrk changes
    # #         heap_len = int(mem_ends[1] - mem_starts[1])
    # #         if heap_len < 0:
    # #             heap_len = 0
    # #         if heap_len > len(mem[1]):
    # #             heap_len = len(mem[1])
    # #         heap_hash = hash_memory_segment(mem[1][:heap_len])
    # #     else:
    # #         heap_hash = hash_memory_segment(mem[1])
    # #     mem_info += f"heap_hash:{heap_hash}"
    # # if mem is not None and len(mem) >= 3:
    # #     if mem_starts is not None and mem_ends is not None:
    # #         stack_len = int(mem_ends[2] - mem_starts[2])
    # #         if stack_len < 0:
    # #             stack_len = 0
    # #         if stack_len > len(mem[2]):
    # #             stack_len = len(mem[2])
    # #         stack_hash = hash_memory_segment(mem[2][:stack_len])
    # #     else:
    # #         stack_hash = hash_memory_segment(mem[2])
    # #     mem_info += f" stack_hash:{stack_hash}"
    #
    # # print("inst=",inst_nr, "op=",name, "pc=",pc, "gas=",gas,
    # #       "r1=",reg1, "r2=",reg2, "r3=",reg3,
    # #       "imm1=",imm1, "imm2=",imm2, "off1=",off1, "off2=",off2, context, mem_info)
    #
    # # Format opcode name with fixed width (22 chars)
    name_str = name
    name_pad = 22 - len(name_str)
    if name_pad > 0:
        name_str = name_str + (" " * name_pad)
    #
    # # Format registers with fixed width (21 chars) for even spacing.
    regs_str = ""
    for i in range(len(regs)):
        s = str(regs[i])
        pad = 21 - len(s)
        if pad > 0:
            regs_str += (" " * pad) + s
        else:
            regs_str += s
        if i != len(regs) - 1:
            regs_str += " "

    # # Fixed width for inst_nr and pc (4 chars each, right-aligned)
    inst_str = str(inst_nr)
    if len(inst_str) < 4:
        inst_str = (" " * (4 - len(inst_str))) + inst_str
    #
    pc_str = str(pc)
    if len(pc_str) < 4:
        pc_str = (" " * (4 - len(pc_str))) + pc_str

    # Note: uncomment when logging timing info
    # Compute elapsed time if start_time provided (debug; uses objmode)
    # if start_time > 0.0:
    #     with objmode(tnow='float64'):
    #         tnow = _pytime.perf_counter()
    #     dt_ms = (tnow - start_time) * 1000.0
    #     #print(inst_str, pc_str, name_str, regs_str, mem_info, dt_ms)
    #     print(inst_str, pc_str, name_str, dt_ms)
    # else:
    #     print(inst_str, pc_str, name_str, regs_str, mem_info)

    #print(inst_str, pc_str, name_str, dt_ms)
    print(inst_str, pc_str, name_str, gas, regs_str, mem_info)


@njit(int32(
    uint32,          # pc
    uint64,          # gas
    uint32,          # inst_nr
    uint32,          # skip_len

    uint8[::1],      # code
    uint32,          # code_size
    int32[::1],      # inst_arg_len_array
    int32[::1],      # pc_to_inst_index
    uint8[::1],      # basic_block_start_mask
    int32[::1],      # opcode_scheme_array (len 256)
    uint32[::1],     # jump_table_array

    uint64[::1],     # mem_section_starts
    uint64[::1],     # mem_section_ends
    u8_array_list,   # section_arrays : List[uint8[:]]
    u64_array_list,  # acl_bitmaps
    int32[::1],      # section_access
    uint64[::1],     # heap_info (len 3)

    uint64[::1],     # reg (len 13)

    boolean,         # logging_enabled
    types.ListType(types.unicode_type),  # opcode_names list

    # Gas model parameters
    int32[::1],      # block_starts_sorted
    uint64[::1],     # block_gas_costs (parallel to block_starts_sorted)
    int32,           # current_block_start_in (-1 if none)
    boolean,         # skip_first_block_charge (for page-fault resumption)
    uint64,          # native_gas_cost (0 disables the hostcall 0 fast path)

    uint64[::1],     # registers_out
    int64[::1],      # state_out
    int64[::1],      # heap_grew_out
), cache=NUMBA_CACHE)
def invoke_native(
        pc_start,
        gas_start,
        inst_start,
        initial_skip_len,

        code,
        code_size,
        inst_arg_len,
        pc_to_inst_index,
        basic_block_start_mask,
        opcode_scheme,
        jump_table,

        mem_section_starts,
        mem_section_ends,
        section_arrays,
        acl_bitmaps,
        section_access,
        heap_info,  # [current_heap_end, next_section_start, mem_writable_value]

        registers_in,

        logging,
        opcode_names,

        # Gas model parameters
        block_starts_sorted,
        block_gas_costs,
        current_block_start_in,
        skip_first_block_charge,
        native_gas_cost,

        registers_out,
        state_out,
        heap_grew_out
):
    """
    Numba compiled core interpreter loop

    GP-0.8.1-eq:A.2,A.22 | Resolve indirect jumps against unsigned 32-bit
    jump-table entries without sentinel collisions on negative jump distances.
    GP-0.8.1-section:A.5.10,A.5.12,A.5.13 | Mask immediate rotation counts,
    clamp both load_imm_jump_ind register operands, and evaluate div_u_32's
    zero-divisor check on the low 32 bits.

    Returns:
        Error code (0 = success, >0 = specific error)
    """
    pc = U32(pc_start)
    gas = U64(gas_start)
    status = EXIT_RESUME
    exit_value = I64(0)
    skip_len = I64(initial_skip_len)
    inst_nr = U32(inst_start)

    # Copy registers into the reusable output buffer and use it as the local register file.
    reg = registers_out
    for i in range(len(registers_in)):
        reg[i] = registers_in[i]

    timing_enabled = False
    start_time = 0.0    # Note: only used when timing_enabled == True to measure time per opcode

    # Gas model: track current block start for block-based gas charging
    current_block_start = current_block_start_in
    # Resolve the entry PC even when the caller restored an already-paid block.
    lookup_block = True
    n_blocks = len(block_starts_sorted)

    # Local state array for logging: [inst_nr, opcode, pc, gas, start_time]
    if logging:
        local_state = np.empty(5, dtype=np.int64)

    while status == EXIT_RESUME:
        # Note: enable when we want to run perf checks
        # if logging and timing_enabled:
        #     with objmode(t0='float64'):
        #         t0 = _pytime.perf_counter()
        #     start_time = t0

        if pc >= code_size:
            return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, 0, skip_len, ERROR_PANIC_TRAP, current_block_start)

        inst_index = -1
        npi = int(pc)
        if npi >= 0 and npi < len(pc_to_inst_index):
            inst_index = pc_to_inst_index[npi]

        if inst_index < 0:
            return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)

        # GP-0.8.0-eq:A.8 - charge when entering a new basic block
        if n_blocks > 0 and (lookup_block or current_block_start < 0):
            block_idx = get_block_index_jit(block_starts_sorted, I32(pc))
            if block_idx >= 0:
                if current_block_start < 0:
                    block_cost = U64(block_gas_costs[block_idx])
                    if gas < block_cost:
                        return sync_state_and_return(reg, registers_out, state_out, OUT_OF_GAS, pc, gas, inst_nr, 0, skip_len, ERROR_NONE, current_block_start)
                    gas = U64(gas - block_cost)

                current_block_start = block_starts_sorted[block_idx]

        # Reuse the block until a terminator resets current_block_start.
        lookup_block = False

        # Fetch opcode and decode
        opcode = code[pc]
        inst_type = opcode_scheme[opcode]
        skip_len = inst_arg_len[inst_index] + 1
        inst_nr += 1

        if logging:
            local_state[0] = inst_nr
            local_state[1] = opcode
            local_state[2] = pc
            local_state[3] = gas
            local_state[4] = start_time  # Will be converted to float in log function

        # GP-0.8.0-section:A.5.1
        if inst_type == inst_none:  # InstructionType.none
            if opcode == op_trap:
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
            elif opcode == op_fallthrough:
                if branch_jit(pc, skip_len, True, basic_block_start_mask, I64(-1)) < 0:
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_BRANCH, current_block_start)
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                pass
            elif opcode == op_unlikely:
                # Hint instruction - no-op, just continue to next instruction
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                pass
            else:
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)

        # GP-0.8.0-section:A.5.2
        elif inst_type == inst_imm:  # InstructionType.imm
            l_x = min(4, inst_arg_len[inst_index])
            v_x = pvm_X_jit(read_uint_jit(code, pc + 1, l_x), l_x)

            if opcode == op_ecalli:
                # The gas host call has no memory or context dependencies, so this can be handle in the Numba sandbox
                # (only if logging is disabled)
                if not logging and v_x == HC_GAS and native_gas_cost > 0 and gas >= native_gas_cost:
                    gas = U64(gas - native_gas_cost)
                    reg[7] = gas
                    pc = U32(pc + skip_len)
                    continue
                exit_value = I64(v_x)
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                return sync_state_and_return(reg, registers_out, state_out, EXIT_HOST_HALT, pc, gas, inst_nr, exit_value, skip_len, ERROR_NONE, current_block_start)
            else:
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)

        # GP-0.8.0-section:A.5.3
        elif inst_type == inst_reg_ext_imm:  # InstructionType.reg_ext_imm
            r_a = min(12, code[pc + 1] % 16)
            v_x = read_uint_jit(code, pc + 2, 8)

            if opcode == op_load_imm_64:
                reg[r_a] = v_x
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
            else:
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)

        # GP-0.8.0-section:A.5.4
        elif inst_type == inst_imm_imm:
            l_x = min(4, code[pc + 1] % 8)
            l_y = min(4, max(0, inst_arg_len[inst_index] - l_x - 1))
            v_x = pvm_X_jit(read_uint_jit(code, pc + 2, l_x), np.uint8(l_x))
            v_y = pvm_X_jit(read_uint_jit(code, pc + 2 + l_x, l_y), np.uint8(l_y))

            if opcode == op_store_imm_u8:
                mem_status, fault_addr = mem_write_jit(v_x, U64(v_y) & U64(0xFF), U8(1), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if mem_status == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if mem_status < 0:
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(fault_addr), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                if logging:
                    log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
            elif opcode == op_store_imm_u16:
                mem_status, fault_addr = mem_write_jit(v_x, U64(v_y) & U64(0xFFFF), U8(2), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if mem_status == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if mem_status < 0:
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(fault_addr), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                if logging:
                    log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
            elif opcode == op_store_imm_u32:
                mem_status, fault_addr = mem_write_jit(v_x, U64(v_y) & U32_MASK, U8(4), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if mem_status == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if mem_status < 0:
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(fault_addr), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                if logging:
                    log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
            elif opcode == op_store_imm_u64:
                mem_status, fault_addr = mem_write_jit(v_x, v_y, U8(8), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if mem_status == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if mem_status < 0:
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(fault_addr), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                if logging:
                    log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
            else:
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)

        # GP-0.8.0-section:A.5.5
        elif inst_type == inst_offset:
            l_x = min(4, inst_arg_len[inst_index])
            v_x = pvm_Z_jit(read_uint_jit(code, pc + 1, l_x), l_x)

            if opcode == op_jump:
                branch_result = branch_jit(pc, v_x, True, basic_block_start_mask, I64(-1))
                if branch_result == I32(-1):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_BRANCH, current_block_start)
                skip_len = v_x
                if logging:
                    log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
            else:
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)

        # GP-0.8.0-section:A.5.6
        elif inst_type == inst_reg_imm:
            r_a = min(12, code[pc + 1] % 16)
            l_x = min(4, max(0, inst_arg_len[inst_index] - 1))
            v_x = pvm_X_jit(read_uint_jit(code, pc + 2, l_x), np.uint8(l_x))

            if opcode == op_jump_ind:
                jump_target = U32(((U64(reg[r_a]) + U64(v_x)) & U32_MASK))
                djump_status, djump_skip = djump_jit(jump_target, jump_table, pc, basic_block_start_mask)
                if djump_status == I32(-1):
                    skip_len = I64(0)
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_HALT, pc, gas, inst_nr, exit_value, skip_len, ERROR_NONE, current_block_start)
                elif djump_status == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_DJUMP, current_block_start)
                else:
                    skip_len = djump_skip
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_load_imm:
                reg[r_a] = v_x
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_load_u8:
                status_read, loaded_value = mem_read_jit(v_x, U8(1), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if status_read == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if status_read != I32(0):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(loaded_value), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                reg[r_a] = loaded_value
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_load_i8:
                status_read, loaded_value = mem_read_jit(v_x, U8(1), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if status_read == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if status_read != I32(0):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(loaded_value), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                reg[r_a] = pvm_X_jit(loaded_value, U8(1))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_load_u16:
                status_read, loaded_value = mem_read_jit(v_x, U8(2), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if status_read == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if status_read != I32(0):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(loaded_value), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                reg[r_a] = loaded_value

            elif opcode == op_load_i16:
                status_read, loaded_value = mem_read_jit(v_x, U8(2), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if status_read == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if status_read != I32(0):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(loaded_value), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                reg[r_a] = pvm_X_jit(loaded_value, U8(2))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_load_u32:
                status_read, loaded_value = mem_read_jit(v_x, U8(4), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if status_read == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if status_read != I32(0):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(loaded_value), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                reg[r_a] = loaded_value
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_load_i32:
                status_read, loaded_value = mem_read_jit(v_x, U8(4), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if status_read == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if status_read != I32(0):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(loaded_value), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                reg[r_a] = pvm_X_jit(loaded_value, U8(4))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_load_u64:
                status_read, loaded_value = mem_read_jit(v_x, U8(8), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if status_read == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if status_read != I32(0):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(loaded_value), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                reg[r_a] = loaded_value
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_store_u8:
                mem_status, fault_addr = mem_write_jit(v_x, U64(reg[r_a]) & U64(0xFF), U8(1), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if mem_status == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if mem_status < 0:
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(fault_addr), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                if logging:
                    log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_store_u16:
                mem_status, fault_addr = mem_write_jit(v_x, U64(reg[r_a]) & U64(0xFFFF), U8(2), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if mem_status == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if mem_status < 0:
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(fault_addr), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                if logging:
                    _rs2, _rv2 = mem_read_jit(v_x, U8(2), mem_section_starts, mem_section_ends, section_arrays, section_access)
                    log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_store_u32:
                mem_status, fault_addr = mem_write_jit(v_x, U64(reg[r_a]) & U32_MASK, U8(4), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if mem_status == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if mem_status < 0:
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(fault_addr), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                if logging:
                    log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_store_u64:
                mem_status, fault_addr = mem_write_jit(v_x, reg[r_a], U8(8), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if mem_status == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if mem_status < 0:
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(fault_addr), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                if logging:
                    log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            else:
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)

        # GP-0.8.0-section:A.5.7
        elif inst_type == inst_reg_imm_imm:
            r_a = min(12, code[pc + 1] % 16)
            w_a = reg[r_a]

            l_x = min(4, (code[pc + 1] // 16) % 8)
            v_x = pvm_X_jit(read_uint_jit(code, pc + 2, l_x), U8(l_x))

            l_y = min(4, max(0, inst_arg_len[inst_index] - l_x - 1))
            v_y = pvm_X_jit(read_uint_jit(code, pc + 2 + l_x, l_y), U8(l_y))

            if opcode == op_store_imm_ind_u8:
                store_addr = (U64(w_a) + U64(v_x)) & U64_MASK
                mem_status, fault_addr = mem_write_jit(store_addr, U64(v_y) & U64(0xFF), U8(1), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if mem_status == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if mem_status < 0:
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(fault_addr), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_store_imm_ind_u16:
                store_addr = (U64(w_a) + U64(v_x)) & U64_MASK
                mem_status, fault_addr = mem_write_jit(store_addr, U64(v_y) & U64(0xFFFF), U8(2), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if mem_status == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if mem_status < 0:
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(fault_addr), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_store_imm_ind_u32:
                store_addr = (U64(w_a) + U64(v_x)) & U64_MASK
                mem_status, fault_addr = mem_write_jit(store_addr, U64(v_y) & U32_MASK, U8(4), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if mem_status == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if mem_status < 0:
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(fault_addr), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_store_imm_ind_u64:
                store_addr = (U64(w_a) + U64(v_x)) & U64_MASK
                mem_status, fault_addr = mem_write_jit(store_addr, v_y, U8(8), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if mem_status == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if mem_status < 0:
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(fault_addr), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            else:
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)

        # GP-0.8.0-section:A.5.8
        elif inst_type == inst_reg_imm_offset:

            r_a = min(12, code[pc + 1] % 16)
            w_a = reg[r_a]

            l_x = min(4, (code[pc + 1] // 16) % 8)
            v_x = pvm_X_jit(read_uint_jit(code, pc + 2, l_x), U8(l_x))

            l_y = min(4, max(0, inst_arg_len[inst_index] - l_x - 1))
            v_y = pvm_Z_jit(read_uint_jit(code, pc + 2 + l_x, l_y), U8(l_y))

            if opcode == op_load_imm_jump:
                reg[r_a] = v_x
                branch_result = branch_jit(pc, v_y, True, basic_block_start_mask, I64(-1))
                if branch_result == I32(-1):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_BRANCH, current_block_start)
                skip_len = v_y  # Jump with offset
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_branch_eq_imm:
                branch_result = branch_jit(pc, v_y, w_a == v_x, basic_block_start_mask, I64(pc) + skip_len)
                if branch_result == I32(-1):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_BRANCH, current_block_start)
                elif w_a == v_x:
                    skip_len = v_y
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_branch_ne_imm:
                branch_result = branch_jit(pc, v_y, w_a != v_x, basic_block_start_mask, I64(pc) + skip_len)
                if branch_result == I32(-1):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_BRANCH, current_block_start)
                elif w_a != v_x:
                    skip_len = v_y
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_branch_lt_u_imm:
                branch_result = branch_jit(pc, v_y, w_a < v_x, basic_block_start_mask, I64(pc) + skip_len)
                if branch_result == I32(-1):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_BRANCH, current_block_start)
                elif w_a < v_x:
                    skip_len = v_y
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_branch_le_u_imm:
                branch_result = branch_jit(pc, v_y, w_a <= v_x, basic_block_start_mask, I64(pc) + skip_len)
                if branch_result == I32(-1):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_BRANCH, current_block_start)
                elif w_a <= v_x:
                    skip_len = v_y
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_branch_ge_u_imm:
                branch_result = branch_jit(pc, v_y, w_a >= v_x, basic_block_start_mask, I64(pc) + skip_len)
                if branch_result == I32(-1):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_BRANCH, current_block_start)
                elif w_a >= v_x:
                    skip_len = v_y
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_branch_gt_u_imm:
                branch_result = branch_jit(pc, v_y, w_a > v_x, basic_block_start_mask, I64(pc) + skip_len)
                if branch_result == I32(-1):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_BRANCH, current_block_start)
                elif w_a > v_x:
                    skip_len = v_y
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_branch_lt_s_imm:
                branch_result = branch_jit(pc, v_y, pvm_Z_jit(w_a, 8) < pvm_Z_jit(v_x, 8), basic_block_start_mask, I64(pc) + skip_len)
                if branch_result == I32(-1):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_BRANCH, current_block_start)
                elif pvm_Z_jit(w_a, 8) < pvm_Z_jit(v_x, 8):
                    skip_len = v_y
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_branch_le_s_imm:
                branch_result = branch_jit(pc, v_y, pvm_Z_jit(w_a, 8) <= pvm_Z_jit(v_x, 8), basic_block_start_mask, I64(pc) + skip_len)
                if branch_result == I32(-1):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_BRANCH, current_block_start)
                elif pvm_Z_jit(w_a, 8) <= pvm_Z_jit(v_x, 8):
                    skip_len = v_y
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_branch_ge_s_imm:
                branch_result = branch_jit(pc, v_y, pvm_Z_jit(w_a, 8) >= pvm_Z_jit(v_x, 8), basic_block_start_mask, I64(pc) + skip_len)
                if branch_result == I32(-1):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_BRANCH, current_block_start)
                elif pvm_Z_jit(w_a, 8) >= pvm_Z_jit(v_x, 8):
                    skip_len = v_y
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_branch_gt_s_imm:
                branch_result = branch_jit(pc, v_y, pvm_Z_jit(w_a, 8) > pvm_Z_jit(v_x, 8), basic_block_start_mask, I64(pc) + skip_len)
                if branch_result == I32(-1):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_BRANCH, current_block_start)
                elif pvm_Z_jit(w_a, 8) > pvm_Z_jit(v_x, 8):
                    skip_len = v_y
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            else:
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)

        # GP-0.8.0-section:A.5.9
        elif inst_type == inst_reg_reg:

            r_d = min(12, code[pc + 1] % 16)
            r_a = min(12, code[pc + 1] // 16)

            if opcode == op_move_reg:
                reg[r_d] = reg[r_a]
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_count_set_bits_64:
                val = reg[r_a]
                count = U64(0)
                for _ in range(64):
                    count += val & 1
                    val >>= 1
                reg[r_d] = count
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_count_set_bits_32:
                val = U32(U64(reg[r_a]) & U32_MASK)
                count = U64(0)
                for _ in range(32):
                    count += val & 1
                    val >>= 1
                reg[r_d] = count
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_leading_zero_bits_64:
                reg[r_d] = count_leading_zeroes_jit(reg[r_a], U8(64))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_leading_zero_bits_32:
                reg[r_d] = count_leading_zeroes_jit(U64(reg[r_a]) & U32_MASK, U8(32))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_trailing_zero_bits_64:
                reg[r_d] = count_trailing_zeroes_jit(reg[r_a], U8(64))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_trailing_zero_bits_32:
                reg[r_d] = count_trailing_zeroes_jit(U64(reg[r_a]) & U32_MASK, U8(32))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_sign_extend_8:
                reg[r_d] = pvm_Z_inv_jit(pvm_Z_jit(U64(reg[r_a]) & U64(0xFF), 1), U8(8))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_sign_extend_16:
                reg[r_d] = pvm_Z_inv_jit(pvm_Z_jit(U64(reg[r_a]) & U64(0xFFFF), 2), U8(8))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_zero_extend_16:
                reg[r_d] = U64(reg[r_a]) & U64(0xFFFF)
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_reverse_bytes:
                reg[r_d] = reverse_bytes_jit(reg[r_a])
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            else:
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)

        # GP-0.8.0-section:A.5.10
        elif inst_type == inst_reg_reg_imm:

            r_a = min(12, code[pc + 1] % 16)
            r_b = min(12, code[pc + 1] // 16)

            w_a = reg[r_a]
            w_b = reg[r_b]

            l_x = min(4, max(0, inst_arg_len[inst_index] - 1))
            v_x = pvm_X_jit(read_uint_jit(code, pc + 2, l_x), np.uint8(l_x))

            if opcode == op_store_ind_u8:
                store_addr = (U64(w_b) + U64(v_x)) & U64_MASK
                mem_status, fault_addr = mem_write_jit(store_addr, U64(w_a) & U64(0xFF), U8(1), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if mem_status == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if mem_status < 0:
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(fault_addr), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_store_ind_u16:
                store_addr =(U64(w_b) + U64(v_x)) & U64_MASK
                mem_status, fault_addr = mem_write_jit(store_addr, U64(w_a) & U64(0xFFFF), U8(2), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if mem_status == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if mem_status < 0:
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(fault_addr), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_store_ind_u32:
                store_addr = (U64(w_b) + U64(v_x)) & U64_MASK
                mem_status, fault_addr = mem_write_jit(store_addr, U64(w_a) & U32_MASK, U8(4), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if mem_status == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if mem_status < 0:
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(fault_addr), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_store_ind_u64:
                store_addr =  (U64(w_b) + U64(v_x)) & U64_MASK
                mem_status, fault_addr = mem_write_jit(store_addr, w_a, U8(8), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if mem_status == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if mem_status < 0:
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(fault_addr), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_load_ind_u8:
                load_addr =  (U64(w_b) + U64(v_x)) & U64_MASK
                status_read, loaded_value = mem_read_jit(load_addr, U8(1), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if status_read == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if status_read != I32(0):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(loaded_value), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                reg[r_a] = loaded_value
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_load_ind_i8:
                load_addr = (U64(w_b) + U64(v_x)) & U64_MASK
                status_read, loaded_value = mem_read_jit(load_addr, U8(1), mem_section_starts, mem_section_ends,
                                                         section_arrays, section_access)
                if status_read == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if status_read != I32(0):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(loaded_value), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                reg[r_a] = pvm_Z_inv_jit(pvm_Z_jit(loaded_value, 1), U8(8))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_load_ind_u16:
                load_addr = (U64(w_b) + U64(v_x)) & U64_MASK
                status_read, loaded_value = mem_read_jit(load_addr, U8(2), mem_section_starts, mem_section_ends,
                                                         section_arrays, section_access)
                if status_read == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if status_read != I32(0):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(loaded_value), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                reg[r_a] = loaded_value
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_load_ind_i16:
                load_addr = (U64(w_b) + U64(v_x)) & U64_MASK
                status_read, loaded_value = mem_read_jit(load_addr, U8(2), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if status_read == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if status_read != I32(0):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(loaded_value), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                reg[r_a] = pvm_Z_inv_jit(pvm_Z_jit(loaded_value, 2), U8(8))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_load_ind_u32:
                load_addr = (U64(w_b) + U64(v_x)) & U64_MASK
                status_read, loaded_value = mem_read_jit(load_addr, U8(4), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if status_read == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if status_read != I32(0):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(loaded_value), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                reg[r_a] = loaded_value
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_load_ind_i32:
                load_addr = (U64(w_b) + U64(v_x)) & U64_MASK
                status_read, loaded_value = mem_read_jit(load_addr, U8(4), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if status_read == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if status_read != I32(0):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(loaded_value), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                reg[r_a] = pvm_Z_inv_jit(pvm_Z_jit(loaded_value, 4), U8(8))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_load_ind_u64:
                load_addr = (U64(w_b) + U64(v_x)) & U64_MASK
                status_read, loaded_value = mem_read_jit(load_addr, U8(8), mem_section_starts, mem_section_ends, section_arrays, section_access)
                if status_read == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)
                if status_read != I32(0):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PAGE_FAULT, pc, gas, inst_nr, I64(loaded_value), skip_len, ERROR_MEMORY_FAULT, current_block_start)
                reg[r_a] = loaded_value
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_add_imm_32:
                wb_vx_32 = (U64(w_b) + U64(v_x)) & U32_MASK
                reg[r_a] = pvm_X_jit(U32(wb_vx_32), np.uint8(4))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_and_imm:
                reg[r_a] = w_b & v_x
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_xor_imm:
                reg[r_a] = w_b ^ v_x
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_or_imm:
                reg[r_a] = w_b | v_x
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_mul_imm_32:
                prod32 = (U64(w_b) * U64(v_x)) & U32_MASK
                reg[r_a] = pvm_X_jit(U32(prod32), np.uint8(4))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_set_lt_u_imm:
                reg[r_a] = U64(1) if w_b < v_x else U64(0)
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_set_lt_s_imm:
                reg[r_a] = U64(1) if pvm_Z_jit(w_b, 8) < pvm_Z_jit(v_x, 8) else U64(0)
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_shlo_l_imm_32:
                sh = U64(v_x) & U64(31)
                reg[r_a] = pvm_X_jit(U32((U64(w_b) << sh) & U32_MASK), U8(4))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_shlo_r_imm_32:
                reg[r_a] = pvm_X_jit(U32(w_b) >> U32(U32(v_x) & U32(31)), U8(4))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_shar_r_imm_32:
                reg[r_a] = pvm_Z_inv_jit(I32(pvm_Z_jit(U32(w_b), 4)) >> I64(U32(v_x) & U32(31)), U8(8))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_neg_add_imm_32:
                diff32 = (U64(v_x) - U64(w_b)) & U32_MASK
                reg[r_a] = pvm_X_jit(U32(diff32), U8(4))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_set_gt_u_imm:
                reg[r_a] = U64(1) if w_b > v_x else U64(0)
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_set_gt_s_imm:
                reg[r_a] = U64(1) if pvm_Z_jit(w_b, 8) > pvm_Z_jit(v_x, 8) else U64(0)
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_shlo_l_imm_alt_32:
                sh = U64(w_b) & U64(31)
                reg[r_a] = pvm_X_jit(U32((U64(v_x) << sh) & U32_MASK), U8(4))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_shlo_r_imm_alt_32:
                reg[r_a] = pvm_X_jit(U32(v_x) >> U32(U32(w_b) & U32(31)), U8(4))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_shar_r_imm_alt_32:
                reg[r_a] = pvm_Z_inv_jit(I32(pvm_Z_jit(U32(v_x), 4)) >> I64(U32(w_b) & U32(31)), U8(8))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_cmov_iz_imm:
                if w_b == 0:
                    reg[r_a] = v_x
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_cmov_nz_imm:
                if w_b != 0:
                    reg[r_a] = v_x
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_add_imm_64:
                reg[r_a] = (U64(w_b) + U64(v_x)) & U64_MASK
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_mul_imm_64:
                reg[r_a] = (U64(w_b) * U64(v_x)) & U64_MASK
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_shlo_l_imm_64:
                sh = U64(v_x) & U64(63)
                reg[r_a] = (U64(w_b) << sh) & U64_MASK
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_shlo_r_imm_64:
                reg[r_a] = U64(w_b) >> U64(U64(v_x) & U64(63))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_shar_r_imm_64:
                reg[r_a] = pvm_Z_inv_jit(I64(pvm_Z_jit(w_b, 8)) >> I64(U64(v_x) & U64(63)), U8(8))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_neg_add_imm_64:
                reg[r_a] = (U64(v_x) - U64(w_b)) & U64_MASK
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_shlo_l_imm_alt_64:
                sh = U64(w_b) & U64(63)
                reg[r_a] = (U64(v_x) << sh) & U64_MASK
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_shlo_r_imm_alt_64:
                reg[r_a] = v_x >> U64(w_b & U64(63))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_shar_r_imm_alt_64:
                reg[r_a] = pvm_Z_inv_jit(I64(pvm_Z_jit(v_x, 8)) >> I64(U64(w_b) & U64(63)), U8(8))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_rot_r_64_imm:
                reg[r_a] = rori64_jit(w_b, U64(v_x) & U64(63))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_rot_r_64_imm_alt:
                reg[r_a] = rori64_jit(v_x, U64(w_b) & U64(63))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_rot_r_32_imm:
                reg[r_a] = pvm_X_jit(rori32_jit(U32(w_b), U32(v_x) & U32(31)), U8(4))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_rot_r_32_imm_alt:
                reg[r_a] = pvm_X_jit(rori32_jit(U32(v_x), U32(w_b) & U32(31)), U8(4))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            else:
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)

        # GP-0.8.0-section:A.5.11
        elif inst_type == inst_reg_reg_offset:

            r_a = min(12, code[pc + 1] % 16)
            r_b = min(12, code[pc + 1] // 16)
            w_a = reg[r_a]
            w_b = reg[r_b]

            l_x = min(4, max(0, inst_arg_len[inst_index] - 1))
            v_x = pvm_Z_jit(read_uint_jit(code, pc + 2, l_x), U8(l_x))

            if opcode == op_branch_eq:
                branch_result = branch_jit(pc, v_x, w_a == w_b, basic_block_start_mask, I64(pc) + skip_len)
                if branch_result == I32(-1):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_BRANCH, current_block_start)
                elif w_a == w_b:
                    skip_len = v_x
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_branch_ne:
                branch_result = branch_jit(pc, v_x, w_a != w_b, basic_block_start_mask, I64(pc) + skip_len)
                if branch_result == I32(-1):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_BRANCH, current_block_start)
                elif w_a != w_b:
                    skip_len = v_x
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_branch_lt_u:
                branch_result = branch_jit(pc, v_x, w_a < w_b, basic_block_start_mask, I64(pc) + skip_len)
                if branch_result == I32(-1):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_BRANCH, current_block_start)
                elif w_a < w_b:
                    skip_len = v_x
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_branch_lt_s:
                branch_result = branch_jit(pc, v_x, pvm_Z_jit(w_a, 8) < pvm_Z_jit(w_b, 8), basic_block_start_mask, I64(pc) + skip_len)
                if branch_result == I32(-1):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_BRANCH, current_block_start)
                elif pvm_Z_jit(w_a, 8) < pvm_Z_jit(w_b, 8):
                    skip_len = v_x
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_branch_ge_u:
                branch_result = branch_jit(pc, v_x, w_a >= w_b, basic_block_start_mask, I64(pc) + skip_len)
                if branch_result == I32(-1):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_BRANCH, current_block_start)
                elif w_a >= w_b:
                    skip_len = v_x
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_branch_ge_s:
                branch_result = branch_jit(pc, v_x, pvm_Z_jit(w_a, 8) >= pvm_Z_jit(w_b, 8), basic_block_start_mask, I64(pc) + skip_len)
                if branch_result == I32(-1):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_BRANCH, current_block_start)
                elif pvm_Z_jit(w_a, 8) >= pvm_Z_jit(w_b, 8):
                    skip_len = v_x
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            else:
                # Invalid opcode
                return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)

        # GP-0.8.1-section:A.5.12
        elif inst_type == inst_reg_reg_imm_imm:
            r_a = min(12, code[pc + 1] % 16)
            r_b = min(12, code[pc + 1] // 16)

            w_b = reg[r_b]

            l_x = min(4, code[pc + 2] % 8)
            v_x = pvm_X_jit(read_uint_jit(code, pc + 3, l_x), U8(l_x))

            l_y = min(4, max(0, inst_arg_len[inst_index] - l_x - 2))
            v_y = pvm_X_jit(read_uint_jit(code, pc + 3 + l_x, l_y), U8(l_y))

            if opcode == op_load_imm_jump_ind:
                reg[r_a] = v_x
                jump_target = (U64(w_b) + U64(v_y)) & U32_MASK
                djump_status, djump_skip = djump_jit(U32(jump_target), jump_table, pc, basic_block_start_mask)
                if djump_status == I32(-1):
                    skip_len = I64(0)
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_HALT, pc, gas, inst_nr, exit_value, skip_len, ERROR_NONE, current_block_start)
                elif djump_status == I32(-2):
                    return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_INVALID_DJUMP, current_block_start)
                else:
                    skip_len = djump_skip
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
            else:
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)

        # GP-0.8.0-section:A.5.13
        elif inst_type == inst_reg_reg_reg:

            r_a = min(12, code[pc + 1] % 16)
            r_b = min(12, code[pc + 1] // 16)
            r_d = min(12, code[pc + 2] & 15)

            w_a = reg[r_a]
            w_b = reg[r_b]

            if opcode == op_add_32:
                wa_wb_32 = (U64(w_a) + U64(w_b)) & U32_MASK
                reg[r_d] = pvm_X_jit(U32(wa_wb_32), U8(4))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_sub_32:
                wa_minus_wb_32 = (U64(w_a) - U64(w_b)) & U32_MASK
                reg[r_d] = pvm_X_jit(U32(wa_minus_wb_32), U8(4))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_mul_32:
                prod32 = (U64(w_a) * U64(w_b)) & U32_MASK
                reg[r_d] = pvm_X_jit(U32(prod32), U8(4))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_div_u_32:
                wb32 = U64(w_b) & U32_MASK
                if wb32 == 0:
                    reg[r_d] = U64(0xFFFFFFFFFFFFFFFF)
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                else:
                    wa32 = U64(w_a) & U32_MASK
                    reg[r_d] = pvm_X_jit(U32(wa32 // wb32), U8(4))
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_div_s_32:
                a_signed = I32(pvm_Z_jit((U64(w_a) & U32_MASK), 4))
                b_signed = I32(pvm_Z_jit((U64(w_b) & U32_MASK), 4))

                if b_signed == 0:
                    reg[r_d] = U64(0xFFFFFFFFFFFFFFFF)
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                elif a_signed == I32(-2 ** 31) and b_signed == I32(-1):
                    reg[r_d] = pvm_Z_inv_jit(a_signed, U8(8))
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                else:
                    reg[r_d] = pvm_Z_inv_jit(pvm_rtz_div_jit(I64(a_signed), I64(b_signed)), U8(8))
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_rem_u_32:
                wb32 = U64(w_b) & U32_MASK
                if wb32 == 0:
                    reg[r_d] = pvm_X_jit(U32(U64(w_a) & U32_MASK), U8(4))
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                else:
                    wa32 = U64(w_a) & U32_MASK
                    reg[r_d] = pvm_X_jit(U32(wa32 % wb32), U8(4))
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_rem_s_32:
                a_signed = pvm_Z_jit((U64(w_a) & U32_MASK), 4)
                b_signed = pvm_Z_jit((U64(w_b) & U32_MASK), 4)

                if b_signed == 0:
                    reg[r_d] = pvm_Z_inv_jit(a_signed, U8(8))
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                elif a_signed == I64(-2 ** 31) and b_signed == I64(-1):
                    reg[r_d] = U64(0)
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                else:
                    reg[r_d] = pvm_Z_inv_jit(pvm_smod_jit(a_signed, b_signed), U8(8))
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_shlo_l_32:
                sh = U64(w_b) & U64(31)
                reg[r_d] = pvm_X_jit(U32((U64(w_a) << sh) & U32_MASK), U8(4))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_shlo_r_32:
                reg[r_d] = pvm_X_jit(U32(w_a) >> U32(U32(w_b) & U32(31)), U8(4))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_shar_r_32:
                reg[r_d] = pvm_Z_inv_jit(I32(pvm_Z_jit(U32(w_a), 4)) >> I64(U32(w_b) & U32(31)), U8(8))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_add_64:
                reg[r_d] =(U64(w_a) + U64(w_b)) & U64_MASK
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_sub_64:
                reg[r_d] = (U64(w_a) - U64(w_b)) & U64_MASK
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_mul_64:
                reg[r_d] = (U64(w_a) * U64(w_b)) & U64_MASK
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_div_u_64:
                if w_b == 0:
                    reg[r_d] = U64(0xFFFFFFFFFFFFFFFF)
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                else:
                    reg[r_d] = w_a // w_b
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_div_s_64:
                if w_b == 0:
                    reg[r_d] = U64(0xFFFFFFFFFFFFFFFF)
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                elif pvm_Z_jit(w_a, 8) == I64(-9223372036854775808) and pvm_Z_jit(w_b, 8) == I64(-1):
                    reg[r_d] = w_a  # Overflow case
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                else:
                    reg[r_d] = pvm_Z_inv_jit(pvm_rtz_div_jit(pvm_Z_jit(w_a, 8), pvm_Z_jit(w_b, 8)), U8(8))
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_rem_u_64:
                if w_b == 0:
                    reg[r_d] = w_a
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                else:
                    reg[r_d] = w_a % w_b
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_rem_s_64:
                a_signed = pvm_Z_jit(w_a, 8)
                b_signed = pvm_Z_jit(w_b, 8)
                if b_signed == 0:
                    reg[r_d] = pvm_Z_inv_jit(a_signed, U8(8))
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                elif a_signed == I64(-9223372036854775808) and b_signed == I64(-1):
                    reg[r_d] = U64(0)
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)
                else:
                    reg[r_d] = pvm_Z_inv_jit(pvm_smod_jit(a_signed, b_signed), U8(8))
                    if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_shlo_l_64:
                sh = U64(w_b) & U64(63)
                reg[r_d] = (U64(w_a) << sh) & U64_MASK
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_shlo_r_64:
                reg[r_d] = U64(w_a) >> U64(U64(w_b) & U64(63))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_shar_r_64:
                reg[r_d] = pvm_Z_inv_jit(I64(pvm_Z_jit(w_a, 8)) >> I64(U64(w_b) & U64(63)), U8(8))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_and:
                reg[r_d] = w_a & w_b
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_xor:
                reg[r_d] = w_a ^ w_b
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_or:
                reg[r_d] = w_a | w_b
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_mul_upper_s_s:
                hi, lo = imul64wide_jit(I64(w_a), I64(w_b))
                reg[r_d] = pvm_Z_inv_jit(I64(hi), U8(8))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_mul_upper_u_u:
                hi, lo = umul64wide_jit(w_a, w_b)
                reg[r_d] = hi
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_mul_upper_s_u:
                hi, lo = smul_u64wide_jit(I64(w_a), w_b)
                reg[r_d] = pvm_Z_inv_jit(I64(hi), U8(8))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_set_lt_u:
                reg[r_d] = U64(1) if w_a < w_b else U64(0)
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_set_lt_s:
                reg[r_d] = U64(1) if pvm_Z_jit(w_a, 8) < pvm_Z_jit(w_b, 8) else U64(0)
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_cmov_iz:
                if w_b == 0:
                    reg[r_d] = w_a
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_cmov_nz:
                if w_b != 0:
                    reg[r_d] = w_a
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_rot_l_64:
                reg[r_d] = roli64_jit(w_a, U64(w_b) & U64(63))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_rot_l_32:
                reg[r_d] = pvm_X_jit(roli32_jit(U32(w_a), U32(U32(w_b) & U32(31))), U8(4))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_rot_r_64:
                reg[r_d] = rori64_jit(w_a, U64(w_b) & U64(63))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_rot_r_32:
                reg[r_d] = pvm_X_jit(rori32_jit(U32(w_a), U32(U32(w_b) & U32(31))), U8(4))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_and_inv:
                reg[r_d] = w_a & U64(~w_b)
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_or_inv:
                reg[r_d] = w_a | U64(~w_b)
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_xnor:
                reg[r_d] = U64(~(w_a ^ w_b))
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_max:
                reg[r_d] = w_a if pvm_Z_jit(w_a, 8) >= pvm_Z_jit(w_b, 8) else w_b
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_max_u:
                reg[r_d] = w_a if w_a >= w_b else w_b
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_min:
                reg[r_d] = w_a if pvm_Z_jit(w_a, 8) <= pvm_Z_jit(w_b, 8) else w_b
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            elif opcode == op_min_u:
                reg[r_d] = w_a if w_a <= w_b else w_b
                if logging: log(opcode_names, local_state, reg, section_arrays, mem_section_starts, mem_section_ends)

            else:
                return sync_state_and_return(reg, registers_out, state_out, EXIT_PANIC, pc, gas, inst_nr, exit_value, skip_len, ERROR_PANIC_TRAP, current_block_start)

        if opcode in TERMINATORS:
            current_block_start = I32(-1)
        pc = U32(pc + skip_len)

    # Finally, copy local state to state output
    return sync_state_and_return(reg, registers_out, state_out, status, pc, gas, inst_nr, exit_value, skip_len, ERROR_NONE, current_block_start)


class PVMInterpreter:

    @staticmethod
    def alloc_memory(
        rom_start: int,
        rom_size: int,
        rom_contents: bytes,
        heap_start: int,
        heap_size: int,
        heap_contents: bytes,
        stack_start: int,
        stack_size: int,
        argument_start: int,
        argument_size: int,
        argument_contents: bytes,
    ) -> PVMMemory:
        mem = PVMMemory(
            rom=MemorySection(address=rom_start, size=rom_size, contents=rom_contents, acl=MEM_R),
            heap=MemorySection(address=heap_start, size=heap_size, contents=heap_contents, acl=MEM_W),
            stack=MemorySection(address=stack_start, size=stack_size, contents=bytes(stack_size), acl=MEM_W),
            arguments=MemorySection(address=argument_start, size=argument_size, contents=argument_contents, acl=MEM_R),
        )
        mem.heap_base = heap_start
        mem.heap_ptr = heap_start + heap_size
        mem.stack_base = stack_start
        return mem

    def __init__(self, program: PVMProgram, logger=None):

        self.name = program.name
        self.reg: npt.NDArray[U64] = np.zeros(13, dtype=U64)
        self.inst_nr: U32 = U32(0)
        self.pc: U32 = U32(0)
        self.opcode: int = 0
        self.skip_len: int = 0
        self.gas: I64 = I64(0)
        self.native_gas_cost = 0
        self.code: npt.NDArray[U8] = np.array(1, dtype=U8)
        self.code_size: U64 = U64(0)
        self.code_length: int = 0
        self.jump_table = []
        self.basic_block_starts_set = set()

        self.inst_bitmask: List[bool] = []
        self.inst_pos: Dict[int, int] = {0: 0}
        self.inst_arg_len: List[int] = []
        self.basic_block_start_mask = np.array([], dtype=np.uint8)

        self.mem: PVMMemory = None
        self.status: int = ExitReason.resume.value
        self.exit_value: int = None

        # Initialize memory operation lookups
        self._init_mem_ops_lookup()

        # Initialize memory sections storage
        self.mem_sections = []
        self.mem_section_acl = []
        self.mem_section_access = []
        self.mem_section_starts = np.array([], dtype=U32)
        self.mem_section_ends = np.array([], dtype=U32)
        self.mem_section_size = np.array([], dtype=U32)
        self._linked_memory_signature = None

        self._mem_addr: int = -1

        self.pc = U32(0)
        self.gas = I64(0)
        self.name = program.name
        self.mem = program.memory
        code_cache_key = id(program.code)
        cached_code = _CODE_METADATA_CACHE.get(code_cache_key)

        if cached_code is None:
            original_code = np.array(program.code.code, dtype=U8)
            code_length = len(original_code)
            code = np.zeros(code_length + 25, dtype=U8)
            code[:code_length] = original_code
            code[code_length] = U8(op_trap)
            jump_table = [x.value for x in program.code.jump_table]
            inst_bitmask = program.code.opcode_bitmask

            inst_pos, inst_arg_len, code_valid = decode_instructions(original_code, inst_bitmask)
            basic_block_starts_set = detect_basic_blocks(
                code=bytes(code),
                code_length=code_length,
                inst_pos=inst_pos,
                inst_arg_len=inst_arg_len,
            )

            inst_pos_keys = np.array(list(inst_pos.keys()), dtype=np.int32)
            inst_pos_vals = np.array(list(inst_pos.values()), dtype=np.int32)
            inst_arg_len_array = np.array(inst_arg_len, dtype=np.int32)
            #opcode_scheme_array = _opcode_scheme_array()
            self.opcode_scheme_array = np.full(256, 255, dtype=np.int32)
            for opcode, scheme in OpcodeScheme.items():
                self.opcode_scheme_array[opcode] = scheme.value

            if inst_pos_keys.size > 0:
                max_pc = int(max(inst_pos_keys))
                size = max_pc + 1
            else:
                size = int(len(code))
            pc_to_inst_index = np.full(size, -1, dtype=np.int32)
            for k, v in zip(inst_pos_keys, inst_pos_vals):
                idx = int(k)
                if 0 <= idx < size:
                    pc_to_inst_index[idx] = int(v)
            basic_block_start_mask = np.zeros(size, dtype=np.uint8)
            for start in basic_block_starts_set:
                idx = int(start)
                if 0 <= idx < size:
                    basic_block_start_mask[idx] = np.uint8(1)

            cached_code = {
                "code_object": program.code,
                "code": code,
                "code_length": code_length,
                "code_size": U64(code_length),
                "code_valid": code_valid,
                "jump_table": jump_table,
                # GP-0.8.1-eq:A.2 permits unsigned 32-bit jump-table entries (z <= 4).
                "jump_table_array": np.array(jump_table, dtype=np.uint32),
                "inst_bitmask": inst_bitmask,
                "inst_pos": inst_pos,
                "inst_arg_len": inst_arg_len,
                "basic_block_starts_set": basic_block_starts_set,
                "inst_pos_keys": inst_pos_keys,
                "inst_pos_vals": inst_pos_vals,
                "inst_arg_len_array": inst_arg_len_array,
                "opcode_scheme_array": self.opcode_scheme_array,
                "pc_to_inst_index": pc_to_inst_index,
                "basic_block_start_mask": basic_block_start_mask,
            }
            if len(_CODE_METADATA_CACHE) >= _CODE_METADATA_CACHE_LIMIT:
                _CODE_METADATA_CACHE.pop(next(iter(_CODE_METADATA_CACHE)))
            _CODE_METADATA_CACHE[code_cache_key] = cached_code

        self.code = cached_code["code"]
        self.code_length = cached_code["code_length"]
        self.code_size = cached_code["code_size"]
        self.code_valid = cached_code["code_valid"]
        self.jump_table = cached_code["jump_table"]
        self.inst_bitmask = cached_code["inst_bitmask"]
        self.inst_pos = cached_code["inst_pos"]
        self.inst_arg_len = cached_code["inst_arg_len"]
        self.basic_block_starts_set = cached_code["basic_block_starts_set"]
        self.inst_pos_keys = cached_code["inst_pos_keys"]
        self.inst_pos_vals = cached_code["inst_pos_vals"]
        self.inst_arg_len_array = cached_code["inst_arg_len_array"]
        self.opcode_scheme_array = cached_code["opcode_scheme_array"]
        self.pc_to_inst_index = cached_code["pc_to_inst_index"]
        self.basic_block_start_mask = cached_code["basic_block_start_mask"]
        self.jump_table_array = cached_code["jump_table_array"]

        # Initialize memory sections from the PVMMemory object (just reference where possible)
        self._link_memory(program.memory)

        for idx, val in enumerate(program.registers):
            self.reg[idx] = U64(val)

        self.status = ExitReason.resume.value

        # Create typed List of opcode names (max opcode value is 230)
        # Initialize with "UNKNOWN" for all opcodes
        self.opcode_names = List()
        for i in range(231):
            self.opcode_names.append("UNKNOWN")

        self.log = None
        if logger:
            self.program = program
            from pyjamaz.pvm.debug_logger import PVMDebugLog
            logger_cls = PVMDebugLog
            self.log = logger_cls(pvm=self)
            self.log._pvm = self
            self.log._pvm_id = self.name
            for opcode_val, opcode_name in OpcodeNames.items():
                if opcode_name not in self.log.log_opcodes:
                    self.log.log_opcodes[opcode_name] = 0
                if opcode_val < len(self.opcode_names):
                    self.opcode_names[opcode_val] = str(opcode_name)

        # Note: native (jit) caches, which we sync this back to the python side
        self._jit_mem_cache_dirty = True
        self._jit_section_starts_cache = None
        self._jit_section_ends_cache = None
        self._jit_section_arrays_cache = None
        self._jit_section_access_cache = None
        self._jit_acl_bitmaps_cache = None
        self._registers_out = np.zeros(13, dtype=np.uint64)
        self._state_out = np.zeros(8, dtype=np.int64)
        self._heap_grew_out = np.zeros(1, dtype=np.int64)

        # Prepare heap info (for sbrk)
        current_heap_end = self.mem_section_ends[1] if len(self.mem_section_ends) > 1 else 0
        self.heap_info = np.array(
            [
                current_heap_end,  # current heap end
                self.next_heap_section_start(),
                MEM_WRITABLE  # writable permission value
            ], dtype=np.uint64
        )

        self._init_gas_model(cached_code)

    def get_heap_capacity(self, memory: PVMMemory, heap_section: MemorySection) -> int:
        heap_start = int(heap_section.address)
        next_section_start = PVMMemory.SIZE

        candidates = [memory._rom, memory._stack, memory._args]
        if hasattr(memory, "sections") and memory.sections:
            candidates.extend(memory.sections)

        for section in candidates:
            if section is None:
                continue
            section_start = int(section.address)
            if section_start > heap_start and section_start < next_section_start:
                next_section_start = section_start

        if next_section_start <= heap_start or next_section_start >= PVMMemory.SIZE:
            return int(heap_section.size)

        return max(int(heap_section.size), int(next_section_start - heap_start))


    def next_heap_section_start(self) -> np.uint64:
        if len(self.mem_section_starts) <= 1:
            return np.uint64(0xFFFFFFFF)

        heap_start = int(self.mem_section_starts[1])
        next_section_start = PVMMemory.SIZE

        for idx, section_start in enumerate(self.mem_section_starts):
            if idx == 1:
                continue
            addr = int(section_start)
            if addr > heap_start and addr < next_section_start:
                next_section_start = addr

        if next_section_start >= PVMMemory.SIZE:
            return np.uint64(0xFFFFFFFF)
        return np.uint64(next_section_start)


    def convert_to_numpy(self, memory: PVMMemory, section: MemorySection, length: int) -> npt.NDArray[np.uint8]:
        arr = memory.view_array(int(section.address), int(length))
        if arr.ndim != 1:
            arr = arr.reshape(-1)
        if not arr.flags.c_contiguous:
            arr = np.ascontiguousarray(arr, dtype=np.uint8)
        return arr

    def _init_gas_model(self, cached_code):
        """
        GP-0.8.0-section:A.9 - Basic Blocks and Gas Costs
        Initialize gas model data structures for block-based gas charging.
        """
        # Create gas model
        self.gas_model = GasModel(
            code=bytes(self.code),
            inst_pos=self.inst_pos,
            inst_arg_len=self.inst_arg_len,
        )

        block_gas = cached_code.get("basic_block_gas")
        if block_gas is None:
            # Gas costs depend only on immutable code metadata. Retain them in
            # the bounded code cache, which also keeps the code object alive.
            basic_block_starts = self.basic_block_starts_set if self.code_valid else ()
            block_gas = tuple(
                (start, self.gas_model.compute_block_gas_cost(start))
                for start in sorted(basic_block_starts)
            )
            cached_code["basic_block_gas"] = block_gas

        # Numba expects writable arrays; keep those and the public mapping
        # private to each VM, sharing only the immutable cached cost tuples.
        self.basic_block_gas = dict(block_gas)
        self.basic_block_starts_sorted = list(self.basic_block_gas)
        self.block_starts_array = np.array(self.basic_block_starts_sorted, dtype=np.int32)
        self.block_gas_costs_array = np.array(list(self.basic_block_gas.values()), dtype=np.uint64)

        # Track current block start (for pagefault resumption)
        self.current_block_start = -1

    def _link_memory(self, memory):
        # Views share the mmap contents. Rebuild only when the backing memory
        # or page permissions change, including direct edits to the ACL sets.
        pages_r = memory.pages_r
        pages_w = memory.pages_w
        signature = (memory, id(memory._mm), frozenset(pages_r), frozenset(pages_w))
        if signature == self._linked_memory_signature:
            return

        # Store memory sections as numpy arrays with their boundaries
        mem_section_starts = []
        mem_section_ends = []  # This will use paged_tail, not size
        mem_section_size = []

        # Reset caches so we rebuild typed views on next invoke
        self.mem_sections = []
        self.mem_section_acl = []
        self.mem_section_access = []

        self.mem_sections = [None] * 4
        self.mem_section_acl = [None] * 4
        self.mem_section_access = [None] * 4
        mem_section_starts = [0] * 4
        mem_section_ends = [0] * 4
        mem_section_size = [0] * 4

        # Note: CPYTHON memory tracks accessibility in page ACL sets (pages_r/pages_w). For inner PVM pages
        # allocated via hc_pages this can be the only source of truth, so synthesize JIT-visible sections from it.
        if pages_r:
            def addr_is_covered(addr: int) -> bool:
                for start, end in zip(mem_section_starts, mem_section_ends):
                    s = int(start)
                    e = int(end)
                    if e <= s:
                        continue
                    if s <= addr < e:
                        return True
                return False

            readable_pages = sorted(int(pg) for pg in pages_r)
            idx = 0
            while idx < len(readable_pages):
                page = readable_pages[idx]
                addr = page * PVM_PAGE_SIZE

                # Already represented by an explicit section.
                if addr_is_covered(addr):
                    idx += 1
                    continue

                acl = MEM_W if page in pages_w else MEM_R
                run_start = page
                run_end = page
                idx += 1

                # Extend run while pages are contiguous, uncovered, and have same ACL class.
                while idx < len(readable_pages):
                    nxt = readable_pages[idx]
                    nxt_addr = nxt * PVM_PAGE_SIZE
                    if nxt != run_end + 1:
                        break
                    if addr_is_covered(nxt_addr):
                        break
                    nxt_acl = MEM_W if nxt in pages_w else MEM_R
                    if nxt_acl != acl:
                        break
                    run_end = nxt
                    idx += 1

                section_start = run_start * PVM_PAGE_SIZE
                section_size = (run_end - run_start + 1) * PVM_PAGE_SIZE
                contents = memory.view_array(section_start, section_size)

                if contents.ndim != 1:
                    contents = contents.reshape(-1)
                if not contents.flags.c_contiguous:
                    contents = np.ascontiguousarray(contents, dtype=np.uint8)

                self.mem_sections.append(contents)
                self.mem_section_acl.append(np.zeros(0, dtype=np.uint64))
                self.mem_section_access.append(acl)
                mem_section_starts.append(section_start)
                mem_section_ends.append(section_start + section_size)
                mem_section_size.append(section_size)

        self.mem_section_starts = np.array(mem_section_starts, dtype=U32)
        self.mem_section_ends = np.array(mem_section_ends, dtype=U64)
        self.mem_section_size = np.array(mem_section_size, dtype=U32)
        self._jit_mem_cache_dirty = True
        self._jit_section_starts_cache = None
        self._jit_section_ends_cache = None
        self._jit_section_arrays_cache = None
        self._jit_section_access_cache = None
        self._jit_acl_bitmaps_cache = None
        self._linked_memory_signature = signature


    def _prepare_jit_data(self):
        # Convert dictionaries to arrays for JIT access
        if self.inst_pos:
            self.inst_pos_keys = np.array(list(self.inst_pos.keys()), dtype=np.int32)
            self.inst_pos_vals = np.array(list(self.inst_pos.values()), dtype=np.int32)
        else:
            # Empty arrays if no instructions
            self.inst_pos_keys = np.array([], dtype=np.int32)
            self.inst_pos_vals = np.array([], dtype=np.int32)
        self.inst_arg_len_array = np.array(self.inst_arg_len if self.inst_arg_len else [], dtype=np.int32)

        # Build opcode scheme array - use 255 as invalid
        self.opcode_scheme_array = np.full(256, 255, dtype=np.int32)
        for opcode, scheme in OpcodeScheme.items():
            self.opcode_scheme_array[opcode] = scheme.value

        if self.inst_pos_keys.size > 0:
            max_pc = int(max(self.inst_pos_keys))
            size = max_pc + 1
        else:
            size = int(self.code_size) if hasattr(self, 'code_size') else 0
        self.pc_to_inst_index = np.full(size, -1, dtype=np.int32)
        for k, v in zip(self.inst_pos_keys, self.inst_pos_vals):
            idx = int(k)
            if 0 <= idx < size:
                self.pc_to_inst_index[idx] = int(v)
        self.basic_block_start_mask = np.zeros(size, dtype=np.uint8)
        for start in self.basic_block_starts_set:
            idx = int(start)
            if 0 <= idx < size:
                self.basic_block_start_mask[idx] = np.uint8(1)

    def _prepare_memory_for_jit(self):
        """
        Build (or reuse) JIT-ready section references.
        Returns: section_starts, section_ends, section_arrays, section_access, acl_bitmaps
        """
        if (not self._jit_mem_cache_dirty and
                self._jit_section_arrays_cache is not None and
                self._jit_section_starts_cache is not None and
                self._jit_section_ends_cache is not None and
                self._jit_section_access_cache is not None and
                self._jit_acl_bitmaps_cache is not None):
            return (self._jit_section_starts_cache,
                    self._jit_section_ends_cache,
                    self._jit_section_arrays_cache,
                    self._jit_section_access_cache,
                    self._jit_acl_bitmaps_cache)

        starts = []
        ends = []
        arrays = List.empty_list(types.uint8[::1])
        access_values = []
        acl_bitmaps = List.empty_list(types.uint64[::1])

        for i, section in enumerate(self.mem_sections):
            if section is None:
                continue

            start_addr = np.uint64(self.mem_section_starts[i])
            end_addr = np.uint64(self.mem_section_ends[i])
            buf = section
            self.mem_sections[i] = buf

            acl_buf = self.mem_section_acl[i]
            if acl_buf is None:
                acl_arr = np.zeros(0, dtype=np.uint64)
            else:
                acl_arr = acl_buf
            self.mem_section_acl[i] = acl_arr

            starts.append(start_addr)
            ends.append(end_addr)
            arrays.append(buf)
            acl_bitmaps.append(acl_arr)
            access = self.mem_section_access[i]
            access_values.append(-1 if access is None else int(access))

        self._jit_section_starts_cache = np.asarray(starts, dtype=np.uint64)
        self._jit_section_ends_cache = np.asarray(ends, dtype=np.uint64)
        self._jit_section_arrays_cache = arrays
        self._jit_acl_bitmaps_cache = acl_bitmaps
        self._jit_section_access_cache = np.asarray(access_values, dtype=np.int32)
        self._jit_mem_cache_dirty = False

        return (self._jit_section_starts_cache,
                self._jit_section_ends_cache,
                self._jit_section_arrays_cache,
                self._jit_section_access_cache,
                self._jit_acl_bitmaps_cache)


    def _init_mem_ops_lookup(self):
        """Initialize memory operation lookups as numpy arrays for fast access"""
        # Create lookup arrays for memory operations
        self.mem_ops_bytes = np.zeros(256, dtype=U8)
        self.mem_ops_read = np.zeros(256, dtype=np.bool_)
        self.mem_ops_write = np.zeros(256, dtype=np.bool_)

        # Populate the lookup arrays from MemOps
        for opcode, ops in MemOps.items():
            self.mem_ops_bytes[opcode] = ops["bytes"]
            self.mem_ops_read[opcode] = ops["read"]
            self.mem_ops_write[opcode] = ops["write"]


    def _sync_memory(self):
        # Sync memory state back to original PVMMemory and MemorySection objects after execution
        if (self.mem_sections and
                len(self.mem_section_starts) > 1 and
                int(self.mem_section_starts[1]) != 0 and
                self.mem._heap):
            heap_start = int(self.mem_section_starts[1])
            heap_ptr = int(self.mem_section_ends[1])
            logical_heap_size = max(0, heap_ptr - heap_start)
            paged_heap_size = page_size(logical_heap_size) if logical_heap_size > 0 else 0

            if paged_heap_size > int(self.mem._heap.size):
                self.mem._heap.size = paged_heap_size

            heap_arr = self.mem_sections[1]
            if heap_arr is not None:
                content_len = min(len(heap_arr), int(self.mem._heap.size))
                self.mem._heap.contents = heap_arr[:content_len]

            self.mem._heap.paged_tail = heap_ptr
            self.mem.heap_ptr = heap_ptr
            if self.mem_section_acl and len(self.mem_section_acl) > 1:
                self.mem._heap.acl_bitmap = self.mem_section_acl[1]

        self.mem._mem_addr = self._mem_addr



    def get_exit_condition(self) -> ExitCondition:
        exit_value = None
        exit_reason = self.status

        if self.status in (ExitReason.host_halt.value, ExitReason.page_fault.value):
            exit_value = self.exit_value
        elif self.status == ExitReason.halt.value:
            mem = bytes()
            try:
                mem = self.mem.read_bytes(self.reg[7], self.reg[8])
            except (PVMMemoryError, PanicError):
                pass
            exit_value = mem
        elif self.status == ExitReason.panic.value:
            exit_value = None
        else:
            exit_value = b''

        return ExitCondition(reason=ExitReason(exit_reason), value=exit_value)


    def next_instruction(self):
        # GP-0.8.0-eq:A.38 (hostcall mutator returns continue/resume)
        inst_index = self.inst_pos[int(self.pc)]
        self.skip_len = self.inst_arg_len[inst_index] + 1
        self.pc = np.uint32((int(self.pc) + int(self.skip_len)) & U32_MASK)


    def get_registers(self):
        return [int(x) for x in self.reg]


    @property
    def gas_paid(self):
        return self.current_block_start >= 0

    @gas_paid.setter
    def gas_paid(self, value):
        self.current_block_start = 0 if value else -1

    def invoke(self, pc: int, gas: int):
        """GP-0.8.1-eq:A.1 | Invoke the PVM using Numba.

        GP-0.8.1-section:A.5.2 | Return the sign-extended host-call immediate
        as an unsigned 64-bit register value.
        """
        checked_gas = validate_pvm_gas(gas)
        # Note: detect if we're resuming from a page fault (skip first block charge)
        skip_first_block_charge = (
            self.status == ExitReason.page_fault.value and int(self.pc) == int(pc)
        )

        self.pc = pc
        self.gas = checked_gas
        self.status = ExitReason.resume.value
        if not self.code_valid or int(pc) not in self.inst_pos:
            self.status = ExitReason.panic.value
            self.exit_value = None
            self.gas_paid = False
            return

        # Note: re-link memory to pick up any sections added via map_section() after init
        self._link_memory(self.mem)

        if len(self.mem_section_ends) > 1:
            self.heap_info[0] = np.uint64(self.mem_section_ends[1])
        self.heap_info[1] = self.next_heap_section_start()
        heap_ptr_before = int(self.heap_info[0])

        # When resuming from a stopping condition (page fault, etc.), start with skip_len=0
        # to execute from the specified PC. Otherwise use the saved skip_len.
        initial_skip_len = 0 if skip_first_block_charge else int(self.skip_len)

        # Prepare memory arrays for JIT
        mem_section_starts, mem_section_ends, section_arrays, section_access, acl_bitmaps = self._prepare_memory_for_jit()

        registers_out = self._registers_out
        # state_out holds: [status, pc, gas, inst_nr, exit_value, skip_len, error_code, current_block_start]
        state_out = self._state_out
        heap_grew_out = self._heap_grew_out
        # The kernel overwrites registers/state on every exit. Reset the
        # optional growth output so a previous invocation cannot leak through.
        heap_grew_out[0] = 0

        # Call the Numba compiled invoke function
        error_code = invoke_native(
            np.uint32(self.pc),
            np.uint64(self.gas),
            np.uint32(self.inst_nr),
            np.uint32(initial_skip_len),

            self.code,
            np.uint32(self.code_size),
            self.inst_arg_len_array,
            self.pc_to_inst_index,
            self.basic_block_start_mask,
            self.opcode_scheme_array,
            self.jump_table_array,

            mem_section_starts,
            mem_section_ends,
            section_arrays,
            acl_bitmaps,
            section_access,
            self.heap_info,

            self.reg,

            False,
            self.opcode_names,

            # Gas model parameters
            self.block_starts_array,
            self.block_gas_costs_array,
            np.int32(self.current_block_start),
            skip_first_block_charge,
            np.uint64(self.native_gas_cost if self.log is None else 0),

            # Outputs
            registers_out,
            state_out,
            heap_grew_out
        )

        # Update state from outputs
        self.reg[:] = registers_out
        self.status = int(state_out[STATE_STATUS])
        pc_out_val = np.uint32(state_out[STATE_PC])
        self.exit_value = int(state_out[STATE_EXIT_VALUE])
        if self.status == ExitReason.host_halt.value:
            # The native state buffer carries the immediate in a signed slot.
            self.exit_value &= (1 << 64) - 1
        skip_len = int(state_out[STATE_SKIP_LEN])
        self.gas = int(state_out[STATE_GAS]) & ((1 << 64) - 1)
        self.inst_nr = np.uint32(state_out[STATE_INST_NR])
        self.current_block_start = int(state_out[STATE_CURRENT_BLOCK_START])
        self.pc = pc_out_val
        self.skip_len = skip_len

        # Handle errors
        if error_code == ERROR_PANIC_TRAP:
            self.status = ExitReason.panic.value
        elif error_code == ERROR_PANIC_INVALID_PC:
            self.status = ExitReason.panic.value
        elif error_code == ERROR_PANIC_INVALID_DJUMP:
            self.status = ExitReason.panic.value
        elif error_code == ERROR_PANIC_INVALID_BRANCH:
            self.status = ExitReason.panic.value
        elif error_code == ERROR_INVALID_OPCODE:
            # No fallback - treat as panic
            self.status = ExitReason.panic.value
        elif error_code == ERROR_MEMORY_FAULT:
            fault_addr = self.exit_value
            # Note: extra safety check, should normally be handled by PVMMmemory, better safe than sorry ;)
            if fault_addr is not None and 0 <= fault_addr < 2 ** 16:
                self.status = ExitReason.panic.value
                self.exit_value = None
            else:
                self.status = ExitReason.page_fault.value
                if fault_addr is not None and fault_addr >= 0:
                    # GP-0.8.0-eq:A.9 (lowest inaccessible page address to be read)
                    fault_addr = fault_addr - (fault_addr % PVM_PAGE_SIZE)
                self.exit_value = fault_addr
        elif error_code != ERROR_NONE:
            # Other errors cause panic
            self.status = ExitReason.panic.value

        if self.status in (ExitReason.halt.value, ExitReason.panic.value):
            self.gas_paid = False

        # Update heap end pointer if it was modified by sbrk
        if len(self.mem_section_ends) > 1:
            self.mem_section_ends[1] = self.heap_info[0]

        # Native writes already update the shared mmap views. Keep the typed
        # lists cached; _link_memory detects layout changes before the next run.

        growth_bytes = int(heap_grew_out[0])
        if growth_bytes > 0 and hasattr(self.mem, "change_acl"):
            first_new_page_addr = ((heap_ptr_before + PVM_PAGE_SIZE - 1) >> PVM_PAGE_SHIFT) << PVM_PAGE_SHIFT
            start_page = first_new_page_addr // PVM_PAGE_SIZE
            grown_pages = growth_bytes // PVM_PAGE_SIZE
            if grown_pages > 0:
                self.mem.change_acl(start_page, grown_pages, MEM_W)

        self._sync_memory()
