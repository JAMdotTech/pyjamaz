from copy import deepcopy
from typing import List

from jamcodec.base import JamBytes

from pyjamaz.exceptions import StateKeyNoResult
from pyjamaz.graypaper_constants import MAXIMUM_AUTHORIZATION_QUEUE_ITEMS, CORE_COUNT, \
    PREIMAGE_EXPUNGE_TIMESLOTS, SIZE_TRANSFER_MEMO, MINIMUM_PUBLIC_SERVICE_ID
from pyjamaz.hashing import blake2b_256_hash
from pyjamaz.models.common import ValidatorData, DeferredTransfer
from pyjamaz.models.state import ServiceAccount, ServicesState
from pyjamaz.hostcalls.models import AccumulateInvocationContext
from pyjamaz.state.base import PREIMAGE_LENGTH_BOUND
from pyjamaz.pvm.constants import ExitCondition, ExitReason, MEM_R
from pyjamaz.pvm.exceptions import PVMMemoryError
from pyjamaz.pvm.invocation import InvocationMutationOutput, PVMLogger
from pyjamaz.pvm import PVMMemory
from pyjamaz.hostcalls.constants import HostCallResult
from pyjamaz.hostcalls import hostcall
from pyjamaz.hostcalls.gas import gas_cost_by_size, gas_cost_by_item_count

U32_MAX = 2 ** 32
SELF = HostCallResult.NONE.value


def _return_result(output: InvocationMutationOutput, result: HostCallResult) -> None:
    output.exit_condition = ExitCondition(reason=ExitReason.resume)
    output.registers[7] = result.value


@hostcall(gas_cost_by_item_count(422, 20, 12))
def hc_bless(
        registers: List[int],
        memory: PVMMemory,
        x: AccumulateInvocationContext,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger | None) -> None:
    """GP-0.8.1-section:B.5.3 (Ω_B) | Set privileged services (host call 16).

    Registers r7 through r12 give the manager ID, a pointer to one little-endian
    u32 assigner ID per core, the delegator ID, the registrar ID, a pointer to
    always-accumulate records, and the number of records. Each record contains
    a little-endian u32 service ID and u64 baseline gas allocation. A value of
    2**64 - 1 in an ID or pointer register keeps the corresponding privilege.
    An assigner entry of 2**32 - 1 keeps the current assigner for that core.

    The manager may replace any privilege. Other callers may reassign only
    the assigner, delegator, or registrar roles they hold. Always-accumulate
    services receive their baseline gas each block, plus gas from work items
    where applicable.

    Unreadable memory causes a panic. The call writes HUH to r7 for an
    unauthorized change or duplicate always-accumulate service, WHO for an
    out-of-range manager, delegator, or registrar ID, and OK on success.
    """
    logger and logger.hc_regs("BLESS", "accumulate")
    manager, assigner_address, delegator, registrar, always_address, count = map(int, registers[7:13])
    caller = x.context.service_account_id
    privileges = x.context.state_context.privileged_services
    manager = privileges.manager if manager == SELF else manager
    delegator = privileges.delegator if delegator == SELF else delegator
    registrar = privileges.registrar if registrar == SELF else registrar

    try:
        assigners = privileges.assigners
        if assigner_address != SELF:
            raw = memory.read_bytes(assigner_address, 4 * CORE_COUNT)
            requested = (int.from_bytes(raw[i:i + 4], 'little') for i in range(0, len(raw), 4))
            assigners = [old if new == U32_MAX - 1 else new
                         for old, new in zip(privileges.assigners, requested, strict=True)]

        always = privileges.always_accumulators
        if always_address != SELF:
            raw = memory.read_bytes(always_address, 12 * count) if count else b''
            always = {
                int.from_bytes(raw[i:i + 4], 'little'): int.from_bytes(raw[i + 4:i + 12], 'little')
                for i in range(0, len(raw), 12)
            }
    except PVMMemoryError:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
        return

    can_change = caller == privileges.manager or (
        manager == privileges.manager
        and (delegator == privileges.delegator or caller == privileges.delegator)
        and (registrar == privileges.registrar or caller == privileges.registrar)
        and always == privileges.always_accumulators
        and all(new == old or caller == old for old, new in zip(privileges.assigners, assigners))
    )
    if not can_change or (always_address != SELF and len(always) != count):
        return _return_result(invocation_output, HostCallResult.HUH)
    if any(not 0 <= service_id < U32_MAX for service_id in (manager, delegator, registrar)):
        return _return_result(invocation_output, HostCallResult.WHO)

    privileges.manager = manager
    privileges.assigners = assigners
    privileges.delegator = delegator
    privileges.registrar = registrar
    privileges.always_accumulators = always
    _return_result(invocation_output, HostCallResult.OK)


@hostcall(1818)
def hc_assign(
        registers: List[int],
        memory: PVMMemory,
        x: AccumulateInvocationContext,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger | None) -> None:
    """GP-0.8.1-section:B.5.3 (Ω_A) | Update a core's authorization queue (host call 17).

    Register r7 gives the core index, r8 points to the fixed-size queue of
    32-byte authorizer hashes, and r9 gives the new assigner's service ID.
    The core's current assigner may replace both the queue, which determines
    the authorizers available for work packages on that core, and its assigner.

    Unreadable memory causes a panic. The call writes CORE to r7 for an
    out-of-range core, HUH for a caller other than the current assigner,
    WHO for an out-of-range new assigner ID, and OK on success.
    """
    logger and logger.hc_regs(f"ASSIGN", "accumulate")
    core_index = int(registers[7])  # Core index to update (0..341)
    o = int(registers[8])  # memory offset (UInt32)
    a = registers[9]  # new assigner service (UInt64)

    if memory.is_accessible(o, 32 * MAXIMUM_AUTHORIZATION_QUEUE_ITEMS, MEM_R):
        authorization_queue = [] #GP: bold_c
        try:
            for idx in range(MAXIMUM_AUTHORIZATION_QUEUE_ITEMS):
                offset = o + idx * 32
                authorization_queue.append(memory.read_bytes(offset, 32))
        except PVMMemoryError:
            authorization_queue = None
    else:
        authorization_queue = None # bold_c = ∇

    if authorization_queue is None:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
        logger and logger.hc_log("ASSIGN PANIC", f"c={core_index}")

    elif core_index >= CORE_COUNT:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = HostCallResult.CORE.value
        logger and logger.hc_log("ASSIGN CORE", f"c={core_index}")

    elif x.context.service_account_id != x.context.state_context.privileged_services.assigners[core_index]:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = HostCallResult.HUH.value
        logger and logger.hc_log("ASSIGN HUH", f"X_s={x.context.service_account_id}")

    elif a >= 2**32:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = HostCallResult.WHO.value
        logger and logger.hc_log("ASSIGN WHO", f"a={a}")

    else:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = HostCallResult.OK.value

        x.context.state_context.authorizer_queues.authorizer_queues[core_index] = authorization_queue
        x.context.state_context.privileged_services.assigners[core_index] = a

        logger and logger.hc_log("ASSIGN OK", f"c={core_index} o={o} a={a}")


@hostcall(gas_cost_by_item_count(1100, 302, 8))
def hc_designate(
        registers: List[int],
        memory: PVMMemory,
        x: AccumulateInvocationContext,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger | None) -> None:
    """GP-0.8.1-section:B.5.3 (Ω_D) | Replace the validator queue (host call 18).

    Register r7 points to the 336-byte validator key records and r8 gives
    their count. The count must be a multiple of three between six and three
    times the core count inclusive. Only the delegator service may update
    the queue.

    Unreadable memory causes a panic. The call writes HUH to r7 for an invalid
    count or unauthorized caller and OK when it replaces the queue.
    """
    logger and logger.hc_regs(f"DESIGNATE", "accumulate")
    o = int(registers[7])  # memory offset (UInt32)

    count = int(registers[8])
    if not memory.is_accessible(o, 336 * count, MEM_R):
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
        return
    if count < 6 or count > 3 * CORE_COUNT or count % 3:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = HostCallResult.HUH.value
        return

    if memory.is_accessible(o, 336 * count, MEM_R):
        validator_queue = [] #GP: bold_v
        try:
            for idx in range(count):
                offset = o + idx * 336
                validator_data = ValidatorData.from_jam_bytes(JamBytes(memory.read_bytes(offset, 336)))
                validator_queue.append(validator_data)
        except PVMMemoryError:
            validator_queue = None # GP: bold_v = ∇
    else:
        validator_queue = None # GP: bold_v = ∇

    if validator_queue is None:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
        logger and logger.hc_log("DESIGNATE PANIC", f"o={o}")

    elif x.context.service_account_id != x.context.state_context.privileged_services.delegator:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = HostCallResult.HUH.value
        logger and logger.hc_log("DESIGNATE HUH", f"Xs={x.context.service_account_id}")

    else:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = HostCallResult.OK.value

        x.context.state_context.validator_queue.validators = validator_queue
        logger and logger.hc_log("DESIGNATE OK", f"o={o}")


@hostcall(103)
def hc_checkpoint(
        registers: List[int],
        memory: PVMMemory,
        x: AccumulateInvocationContext,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger | None) -> None:
    """GP-0.8.1-section:B.5.3 (Ω_C) | Checkpoint Accumulate effects (host call 19).

    Copy the current invocation context into its savepoint so that state
    changes, pending transfers, provided preimages, and a yielded hash through
    that point can survive a panic or an out-of-gas exit. Equation (B.12)
    selects the last savepoint for those exits, or the initial context if no
    checkpoint was made.

    The call takes no register operands and writes the gas remaining after
    its charge to r7.
    """
    logger and logger.hc_regs("CHECKPOINT", "accumulate")
    x.savepoint_context = deepcopy(x.context)
    invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
    invocation_output.registers[7] = invocation_output.gas_limit


@hostcall(3855)
def hc_new(
        registers: List[int],
        memory: PVMMemory,
        x: AccumulateInvocationContext,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger | None) -> None:
    """GP-0.8.1-section:B.5.3 (Ω_N) | Create a service (host call 20).

    Register r7 gives the funding service ID (2**64 - 1 selects the caller),
    r8 gives the requested service ID, r9 gives the funding mode, and r10
    points to a 60-byte descriptor. It contains a 32-byte code hash, a
    little-endian u32 code length, and three little-endian u64 values for the
    minimum per-item Accumulate gas, minimum transfer memo gas, and deposit
    offset. Only the manager may grant a nonzero offset.

    Modes 0 and 2 debit the funder's regular balance and permit the funder
    or its effective supervisor to call. Modes 1 and 3 debit its supervisor
    balance and require the effective supervisor. Modes 0 and 1 fund the
    new account's regular balance, and modes 2 and 3 fund its supervisor
    balance. The caller is the new service's parent and supervisor, and the
    service starts with a pending request for the code preimage. The registrar
    may select an ID below the minimum public service ID. Other creations
    take the next free public ID.

    Unreadable memory causes a panic. The call writes HUH to r7 for an invalid
    code length, mode, or authorization, WHO for a missing funding service,
    CASH for insufficient funds or a funding balance below its threshold,
    and FULL when the selected reserved ID is occupied. On success it writes
    the allocated service ID.
    """
    caller = x.context.service_account_id
    source, requested_id, mode, address = map(int, registers[7:11])
    source = caller if source == SELF else source
    try:
        descriptor = memory.read_bytes(address, 60)
    except PVMMemoryError:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
        return
    code_hash = descriptor[:32]
    code_length = int.from_bytes(descriptor[32:36], 'little')
    accumulate_gas = int.from_bytes(descriptor[36:44], 'little')
    transfer_gas = int.from_bytes(descriptor[44:52], 'little')
    gratis = int.from_bytes(descriptor[52:60], 'little')
    if code_length >= PREIMAGE_LENGTH_BOUND:
        return _return_result(invocation_output, HostCallResult.HUH)

    state = x.context.state_context
    services = state.services
    try:
        funding_account = services.retrieve_service_account(source)
    except StateKeyNoResult:
        return _return_result(invocation_output, HostCallResult.WHO)
    protected_source = mode in (1, 3)
    supervisor = services.effective_supervisor(source, funding_account)
    can_fund = caller == supervisor or (caller == source and not protected_source)
    privileges = state.privileged_services
    if mode > 3 or not can_fund or (gratis and caller != privileges.manager):
        return _return_result(invocation_output, HostCallResult.HUH)

    caller_account = funding_account if source == caller else services.retrieve_service_account(caller)
    account = ServiceAccount(
        code_hash=code_hash, balance=0, gas_limit_accumulate=accumulate_gas,
        gas_limit_on_transfer=transfer_gas, footprint_storage_bytes=0,
        deposit_offset=gratis, footprint_storage_items=0, storage_items={},
        preimages={}, preimage_availability={}, creation_slot=x.timeslot,
        last_accumulation_slot=0, parent_service=caller, supervisor=caller,
        supervisor_creation_slot=caller_account.creation_slot,
    )
    account.update_footprint_add_preimage(code_length)
    deposit = account.threshold_balance
    if mode in (0, 1):
        account.balance = deposit
    else:
        account.supervisor_balance = deposit
    if protected_source:
        funding_account.supervisor_balance -= deposit
    else:
        funding_account.balance -= deposit
    if (funding_account.balance < 0 or funding_account.supervisor_balance < 0
            or funding_account.balance + funding_account.supervisor_balance < funding_account.threshold_balance):
        return _return_result(invocation_output, HostCallResult.CASH)

    if caller == privileges.registrar and requested_id < MINIMUM_PUBLIC_SERVICE_ID:
        service_id = requested_id
        if services.service_exists(service_id):
            return _return_result(invocation_output, HostCallResult.FULL)
    else:
        service_id = x.context.new_service_account_id
        x.context.new_service_account_id = state.check_service_id(
            MINIMUM_PUBLIC_SERVICE_ID
            + (service_id - MINIMUM_PUBLIC_SERVICE_ID + 42) % (U32_MAX - MINIMUM_PUBLIC_SERVICE_ID - 2**8)
        )

    services.store_service_account(source, funding_account)
    services.store_service_account(service_id, account)
    services.store_preimage_availability(service_id, code_hash, code_length, [])
    x.context.modified_accounts.add(source)
    invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
    invocation_output.registers[7] = service_id


@hostcall(1000)
def hc_supervisor(
        registers: List[int],
        memory: PVMMemory,
        x: AccumulateInvocationContext,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger | None) -> None:
    """GP-0.8.1-section:B.5.3 (Ω_V) | Change a supervisor (host call 29).

    Register r7 gives the target service ID and r8 gives the new supervisor's
    ID. A value of 2**64 - 1 selects the caller in either register.
    Only the target's effective supervisor may designate a replacement.
    Equation (9.11) makes the target its own effective supervisor when the
    recorded supervisor is missing or its creation slot differs, so this
    call records the replacement's service ID and creation slot together.

    The call writes WHO to r7 if either service is missing, HUH if the caller
    lacks supervision authority, and OK on success.
    """
    caller = x.context.service_account_id
    target, supervisor = map(int, registers[7:9])
    target = caller if target == SELF else target
    supervisor = caller if supervisor == SELF else supervisor
    services = x.context.state_context.services
    try:
        account = services.retrieve_service_account(target)
        supervisor_account = services.retrieve_service_account(supervisor)
    except StateKeyNoResult:
        return _return_result(invocation_output, HostCallResult.WHO)
    if caller != services.effective_supervisor(target, account):
        return _return_result(invocation_output, HostCallResult.HUH)

    account.supervisor = supervisor
    account.supervisor_creation_slot = supervisor_account.creation_slot
    services.store_service_account(target, account)
    x.context.modified_accounts.add(target)
    _return_result(invocation_output, HostCallResult.OK)


@hostcall(1028)
def hc_upgrade(
        registers: List[int],
        memory: PVMMemory,
        x: AccumulateInvocationContext,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger | None) -> None:
    """GP-0.8.1-section:B.5.3 (Ω_U) | Upgrade service code and gas limits (host call 21).

    Register r7 gives the target service ID (2**64 - 1 selects the caller),
    r8 points to the 32-byte code hash, r9 gives the minimum Accumulate gas
    per work item, and r10 gives the minimum gas per deferred transfer memo.
    The target's code is looked up by hash in its preimage store when invoked.
    The target or its effective supervisor may set these values.

    Unreadable memory causes a panic. The call writes WHO to r7 when the
    target is missing, HUH for an unauthorized caller, and OK on success.
    """
    caller = x.context.service_account_id
    target, address, accumulate_gas, transfer_gas = map(int, registers[7:11])
    target = caller if target == SELF else target
    try:
        code_hash = memory.read_bytes(address, 32)
    except PVMMemoryError:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
        return
    services = x.context.state_context.services
    try:
        account = services.retrieve_service_account(target)
    except StateKeyNoResult:
        return _return_result(invocation_output, HostCallResult.WHO)
    if caller not in (target, services.effective_supervisor(target, account)):
        return _return_result(invocation_output, HostCallResult.HUH)

    account.code_hash = code_hash
    account.gas_limit_accumulate = accumulate_gas
    account.gas_limit_on_transfer = transfer_gas
    services.store_service_account(target, account)
    x.context.modified_accounts.add(target)
    _return_result(invocation_output, HostCallResult.OK)


def hc_transfer(
        registers: List[int],
        memory: PVMMemory,
        x: AccumulateInvocationContext,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger | None) -> None:
    """GP-0.8.1-section:B.5.3 (Ω_T) | Move service funds (host call 22).

    Registers r7 through r12 give the source ID, destination ID, balance mode,
    amount, forwarded gas, and memo pointer. Either ID may be 2**64 - 1
    to select the caller. A zero memo pointer requests an immediate transfer.
    A nonzero pointer supplies a 128-byte memo for a deferred transfer.

    Modes 0 and 2 debit the regular source balance, and modes 1 and 3 debit
    its supervisor balance. Modes 0 and 1 credit the regular destination
    balance, and modes 2 and 3 credit its supervisor balance. The source or
    its effective supervisor can debit the regular balance. Only the effective
    supervisor can debit its supervisor balance. Immediate transfers also
    require the destination or its effective supervisor as caller. An immediate
    transfer within a single account must move funds between its two balances.
    A successful deferred transfer sets aside gas for the receiver's memo.

    Unreadable memory causes a panic. The call writes WHO to r7 for a missing
    account, HUH for invalid mode or authority, and LOW for forwarded gas
    below the receiver's minimum. It writes CASH if either source balance
    would be negative or their sum would fall below the source's threshold,
    and OK on success. A gas budget too small for the applicable charges
    causes an out-of-gas exit.
    """
    logger and logger.hc_regs("TRANSFER", "accumulate")
    gas = int(invocation_output.gas_limit)
    base_cost = 575
    invocation_output.gas_limit = max(0, gas - base_cost)
    if gas < base_cost:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.out_of_gas)
        return

    caller = x.context.service_account_id
    source, target, mode, amount, gas_limit, address = map(int, registers[7:13])
    source = caller if source == SELF else source
    target = caller if target == SELF else target
    try:
        memo = memory.read_bytes(address, SIZE_TRANSFER_MEMO) if address else None
    except PVMMemoryError:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
        return

    services = x.context.state_context.services
    try:
        sender = services.retrieve_service_account(source)
        receiver = sender if source == target else services.retrieve_service_account(target)
    except StateKeyNoResult:
        return _return_result(invocation_output, HostCallResult.WHO)
    protected_source = mode in (1, 3)
    protected_target = mode in (2, 3)
    source_supervisor = services.effective_supervisor(source, sender)
    can_debit = caller == source_supervisor or (caller == source and not protected_source)
    can_credit = memo is not None or (
        caller in (target, services.effective_supervisor(target, receiver))
        and (source != target or mode in (1, 2))
    )
    if mode > 3 or not can_debit or not can_credit:
        return _return_result(invocation_output, HostCallResult.HUH)
    if memo is not None and gas_limit < receiver.gas_limit_on_transfer:
        return _return_result(invocation_output, HostCallResult.LOW)

    if protected_source:
        sender.supervisor_balance -= amount
    else:
        sender.balance -= amount
    if memo is None:
        if protected_target:
            receiver.supervisor_balance += amount
        else:
            receiver.balance += amount
    if (sender.balance < 0 or sender.supervisor_balance < 0
            or sender.balance + sender.supervisor_balance < sender.threshold_balance):
        return _return_result(invocation_output, HostCallResult.CASH)

    if memo is not None:
        remaining = invocation_output.gas_limit - gas_limit
        invocation_output.gas_limit = max(0, remaining)
        if remaining < 0:
            invocation_output.exit_condition = ExitCondition(reason=ExitReason.out_of_gas)
            return
        x.context.deferred_transfers.append(DeferredTransfer(
            sender=source, receiver=target, to_supervisor_balance=protected_target,
            amount=amount, memo=memo, gas_limit=gas_limit,
        ))
    elif source != target:
        services.store_service_account(target, receiver)
        x.context.modified_accounts.add(target)

    services.store_service_account(source, sender)
    x.context.modified_accounts.add(source)
    _return_result(invocation_output, HostCallResult.OK)


@hostcall(458)
def hc_eject(
        registers: List[int],
        memory: PVMMemory,
        x: AccumulateInvocationContext,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger | None) -> None:
    """GP-0.8.1-section:B.5.3 (Ω_J) | Remove an empty service (host call 23).

    Register r7 gives the target service ID. The caller must be its effective
    supervisor. The target must be another service, have no footprint items,
    and have been created before the current slot. On success, the call moves
    both target balances into the caller's regular balance and deletes the
    target account.

    The call writes WHO to r7 for a missing target, HUH if the caller or
    target fails an ejection requirement, and OK on success.
    """
    caller = x.context.service_account_id
    target = int(registers[7])
    services = x.context.state_context.services
    try:
        account = services.retrieve_service_account(target)
    except StateKeyNoResult:
        return _return_result(invocation_output, HostCallResult.WHO)
    if (target == caller or caller != services.effective_supervisor(target, account)
            or account.creation_slot == x.timeslot or account.footprint_storage_items):
        return _return_result(invocation_output, HostCallResult.HUH)

    beneficiary = services.retrieve_service_account(caller)
    beneficiary.balance += account.balance + account.supervisor_balance
    services.store_service_account(caller, beneficiary)
    services.delete_service_account(target)
    x.context.modified_accounts.update((caller, target))
    _return_result(invocation_output, HostCallResult.OK)


@hostcall(643)
def hc_query(
        registers: List[int],
        memory: PVMMemory,
        x: AccumulateInvocationContext,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger | None) -> None:
    """GP-0.8.1-section:B.5.3 (Ω_Q) | Query preimage availability (host call 24).

    Register r7 gives the target service ID (2**64 - 1 selects the caller),
    r8 points to the 32-byte preimage hash, and r9 gives the preimage length.
    A history of zero, one, two, or three slots means pending, available,
    unavailable, or available again, respectively. For a known request, the
    low and high 32 bits of r7 contain the history length and first slot.
    The low and high 32 bits of r8 contain the second and third slots. Absent
    slots are zero.

    The call writes HUH to r7 for a length of 2**32 - 2 or greater, WHO for
    a missing service, and NONE with r8 set to zero for a missing request.
    Unreadable hash memory causes a panic.
    """
    caller = x.context.service_account_id
    target, address, length = map(int, registers[7:10])
    target = caller if target == SELF else target
    if length >= PREIMAGE_LENGTH_BOUND:
        return _return_result(invocation_output, HostCallResult.HUH)
    try:
        preimage_hash = memory.read_bytes(address, 32)
    except PVMMemoryError:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
        return
    services = x.context.state_context.services
    if not services.service_exists(target):
        return _return_result(invocation_output, HostCallResult.WHO)

    invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
    try:
        history = services.retrieve_preimage_availability(target, preimage_hash, length)
    except StateKeyNoResult:
        invocation_output.registers[7] = HostCallResult.NONE.value
        invocation_output.registers[8] = 0
        return
    first, second, third = (list(history) + [0] * 3)[:3]
    invocation_output.registers[7] = len(history) + U32_MAX * first
    invocation_output.registers[8] = second + U32_MAX * third


@hostcall(2193)
def hc_solicit(
        registers: List[int],
        memory: PVMMemory,
        x: AccumulateInvocationContext,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger | None) -> None:
    """GP-0.8.1-section:B.5.3 (Ω_S) | Request a preimage (host call 25).

    Register r7 gives the target service ID (2**64 - 1 selects the caller),
    r8 points to the 32-byte preimage hash, and r9 gives the preimage length.
    The target or its effective supervisor may create a pending request with
    an empty history, or make a preimage with a two-slot history available
    again by appending the current slot. A new request increases the storage
    footprint and can raise the balance threshold.

    Unreadable hash memory causes a panic. The call writes WHO to r7 for a
    missing service, HUH for a length of 2**32 - 2 or greater, an unauthorized
    caller, or an incompatible history, and FULL if the footprint is out of
    range or the combined balances cannot cover it. Success writes OK.
    """
    caller = x.context.service_account_id
    target, address, length = map(int, registers[7:10])
    target = caller if target == SELF else target
    if length >= PREIMAGE_LENGTH_BOUND:
        return _return_result(invocation_output, HostCallResult.HUH)
    try:
        preimage_hash = memory.read_bytes(address, 32)
    except PVMMemoryError:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
        return
    services = x.context.state_context.services
    try:
        account = services.retrieve_service_account(target)
    except StateKeyNoResult:
        return _return_result(invocation_output, HostCallResult.WHO)
    if caller not in (target, services.effective_supervisor(target, account)):
        return _return_result(invocation_output, HostCallResult.HUH)

    try:
        history = services.retrieve_preimage_availability(target, preimage_hash, length)
    except StateKeyNoResult:
        history = []
        account.update_footprint_add_preimage(length)
    else:
        if len(history) != 2:
            return _return_result(invocation_output, HostCallResult.HUH)
        history = [*history, x.timeslot]

    if not account.can_cover_footprint():
        return _return_result(invocation_output, HostCallResult.FULL)
    services.store_service_account(target, account)
    services.store_preimage_availability(target, preimage_hash, length, history)
    x.context.modified_accounts.add(target)
    _return_result(invocation_output, HostCallResult.OK)


@hostcall(3250)
def hc_forget(
        registers: List[int],
        memory: PVMMemory,
        x: AccumulateInvocationContext,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger | None) -> None:
    """GP-0.8.1-section:B.5.3 (Ω_F) | End or expunge a preimage request (host call 26).

    Register r7 gives the target service ID (2**64 - 1 selects the caller),
    r8 points to the 32-byte preimage hash, and r9 gives the preimage length.
    The target or its effective supervisor may cancel a pending request,
    mark an available preimage unavailable, or expunge a preimage after its
    retention period. Cancellation removes the empty history. Marking a
    one-slot history unavailable appends the current slot.

    A two-slot history is expunged with its preimage once the second slot
    precedes the current slot by more than the retention period. A three-slot
    history with the same condition becomes the third slot paired with the
    current slot. Removing a request decreases the service footprint.

    Unreadable hash memory causes a panic. The call writes WHO to r7 for a
    missing service, HUH for a length of 2**32 - 2 or greater, an unauthorized
    caller, a missing request, or an unexpired retention period, and OK
    on success.
    """
    caller = x.context.service_account_id
    target, address, length = map(int, registers[7:10])
    target = caller if target == SELF else target
    if length >= PREIMAGE_LENGTH_BOUND:
        return _return_result(invocation_output, HostCallResult.HUH)
    try:
        preimage_hash = memory.read_bytes(address, 32)
    except PVMMemoryError:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
        return
    services = x.context.state_context.services
    try:
        account = services.retrieve_service_account(target)
    except StateKeyNoResult:
        return _return_result(invocation_output, HostCallResult.WHO)
    if caller not in (target, services.effective_supervisor(target, account)):
        return _return_result(invocation_output, HostCallResult.HUH)
    try:
        history = services.retrieve_preimage_availability(target, preimage_hash, length)
    except StateKeyNoResult:
        return _return_result(invocation_output, HostCallResult.HUH)

    if not history or (len(history) == 2 and history[1] < x.timeslot - PREIMAGE_EXPUNGE_TIMESLOTS):
        services.delete_preimage_availability(target, preimage_hash, length)
        if history:
            services.delete_preimage(target, preimage_hash)
        account.update_footprint_remove_preimage(length)
    elif len(history) == 1:
        services.store_preimage_availability(target, preimage_hash, length, [history[0], x.timeslot])
    elif len(history) == 3 and history[1] < x.timeslot - PREIMAGE_EXPUNGE_TIMESLOTS:
        services.store_preimage_availability(target, preimage_hash, length, [history[2], x.timeslot])
    else:
        return _return_result(invocation_output, HostCallResult.HUH)
    services.store_service_account(target, account)
    x.context.modified_accounts.add(target)
    _return_result(invocation_output, HostCallResult.OK)


@hostcall(98)
def hc_yield(
        registers: List[int],
        memory: PVMMemory,
        x: AccumulateInvocationContext,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger | None) -> None:
    """GP-0.8.1-section:B.5.3 | Set the default Accumulate result (host call 27).

    Register r7 points to the 32-byte result hash. A later yield or an
    explicit 32-byte Accumulate return can override this default. Equation
    (B.12) preserves a checkpointed yield on a panic or out-of-gas exit.

    Unreadable hash memory causes a panic. Success stores the hash in the
    invocation context and writes OK to r7.
    """
    logger and logger.hc_regs(f"YIELD", "accumulate")
    o = registers[7]

    # gp: h
    if memory.is_accessible(o, 32, MEM_R):
        invocation_data = memory.read_bytes(o, 32)
    else:
        invocation_data = None

    if invocation_data is None:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
        logger and logger.hc_log("YIELD PANIC", f"")
    else:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.resume)
        invocation_output.registers[7] = HostCallResult.OK.value
        x.context.invocation_output = invocation_data
        logger and logger.hc_log("YIELD OK", f"invocation_data={invocation_data.hex()}")


@hostcall(gas_cost_by_size(3980, (2264, 9)))
def hc_provide(
        registers: List[int],
        memory: PVMMemory,
        ctx_in: AccumulateInvocationContext,
        services: ServicesState,
        service_id: int,
        invocation_output: InvocationMutationOutput,
        logger: PVMLogger | None) -> None:
    """GP-0.8.1-section:B.5.3 | Provide a requested preimage (host call 28).

    Register r7 gives the target service ID (2**64 - 1 selects the invoking
    service ID), r8 points to the preimage bytes, and r9 gives their length.
    A zero length supplies empty bytes without reading memory. The target
    must have an empty history for the supplied hash and length.
    Success records the service and bytes in the Accumulate context.
    Equations (12.21) and (12.22) integrate the preimage if the request
    remains eligible after merging the invocation results.

    Unreadable preimage memory causes a panic. The call writes WHO to r7 for
    a missing target, HUH for a length of 2**32 - 2 or greater, a request
    without an empty history, or a duplicate provision in this invocation,
    and OK when it stages the preimage.
    """
    target, address, length = map(int, registers[7:10])
    target = service_id if target == SELF else target
    if length >= PREIMAGE_LENGTH_BOUND:
        return _return_result(invocation_output, HostCallResult.HUH)
    try:
        preimage = memory.read_bytes(address, length) if length else b''
    except PVMMemoryError:
        invocation_output.exit_condition = ExitCondition(reason=ExitReason.panic)
        return
    if not services.service_exists(target):
        return _return_result(invocation_output, HostCallResult.WHO)
    try:
        history = services.retrieve_preimage_availability(target, blake2b_256_hash(preimage), length)
    except StateKeyNoResult:
        return _return_result(invocation_output, HostCallResult.HUH)
    if history or (target, preimage) in ctx_in.context.preimages:
        return _return_result(invocation_output, HostCallResult.HUH)
    ctx_in.context.preimages.append((target, preimage))
    _return_result(invocation_output, HostCallResult.OK)
