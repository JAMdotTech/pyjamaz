import typing
from copy import deepcopy
from dataclasses import dataclass, field
from typing import List, Optional, Dict

from jamcodec.mixins import Serializable
from jamcodec.types import U32, Vec, VarInt64, Bytes, H256, U16
from pyjamaz.graypaper_constants import MINIMUM_PUBLIC_SERVICE_ID

from pyjamaz.hashing import blake2b_256_hash
from pyjamaz.models.common import WorkExecResult, DeferredTransfer
from pyjamaz.models.state import AccumulationStateComponents

from pyjamaz.pvm.invocation import InvocationContext
from pyjamaz.pvm.types import PVMCode
from pyjamaz.pvm import PVMMemory


@dataclass
class PvmAccumulateOutput:
    state_context: AccumulationStateComponents
    deferred_transfers: List[DeferredTransfer]
    accumulation_output: Optional[bytes]
    gas_used: int
    preimages: List[typing.Tuple[int, bytes]]
    modified_accounts: set[int] = field(default_factory=set)


@dataclass
class PvmIsAuthorizedOutput:
    work_exec_result: WorkExecResult
    gas_used: int


@dataclass
class PvmRefineOutput:
    work_exec_result: WorkExecResult # r
    export_segments: List[bytes]     # e in GP 0.8.1 Eq. B.6
    gas_used: int                    # u


@dataclass
class AccumulateContextItem:
    """
    GP-0.8.0-eq:B.7 (blackboard_L) | Invocation Result Context

    TODO check service_account_id in state_context.services
    """
    service_account_id: int  # s
    state_context: AccumulationStateComponents  # e
    new_service_account_id: int  # i
    deferred_transfers: List[DeferredTransfer]  # t
    invocation_output: Optional[bytes]  # y
    preimages: List[typing.Tuple[int, bytes]]  # p
    modified_accounts: set[int] = field(default_factory=set)  # w


@dataclass
class AccumulateInvocationContext(InvocationContext):
    """
    GP-0.8.0-eq:B.7 (blackboard_L) | Invocation Result Context
    """
    context: AccumulateContextItem           # GP-0.8.0-eq:B.11 x
    savepoint_context: AccumulateContextItem # GP-0.8.0-eq:B.11 y
    timeslot: int # TODO how to make available?

    @classmethod
    def create_from_accumulation_state(
            cls,
            accumulation_state: AccumulationStateComponents,
            service_account_id: int,
            entropy: bytes,
            timeslot: int,
            modified_accounts: Optional[set[int]] = None,
    ) -> 'AccumulateInvocationContext':
        """GP-0.8.1-eq:B.10 (I) | Initialize the invocation and its checkpoint.

        The first posterior entropy value and the posterior timeslot contribute
        to the next service ID. Both contexts start with any account changes
        already made for this invocation, such as incoming transfers.
        """
        # Generate new unique service id
        check_payload = int.from_bytes(
            blake2b_256_hash(
                VarInt64.encode(service_account_id).to_bytes() +
                entropy +
                VarInt64.encode(timeslot).to_bytes()
            )[:4],
            byteorder='little'
        )

        new_service_account_id = accumulation_state.check_service_id(
            (check_payload % (2 ** 32 - MINIMUM_PUBLIC_SERVICE_ID - 2 ** 8)) + MINIMUM_PUBLIC_SERVICE_ID
        )

        return AccumulateInvocationContext(
            context=AccumulateContextItem(
                service_account_id=service_account_id,
                state_context=accumulation_state,
                new_service_account_id=new_service_account_id,
                deferred_transfers=[],
                invocation_output=None,
                preimages=[],
                modified_accounts=set(modified_accounts or ()),
            ),
            savepoint_context=AccumulateContextItem(
                service_account_id=service_account_id,
                state_context=deepcopy(accumulation_state),
                new_service_account_id=new_service_account_id,
                deferred_transfers=[],
                invocation_output=None,
                preimages=[],
                modified_accounts=set(modified_accounts or ()),
            ),
            timeslot=timeslot
        )


@dataclass
class AccumulatePvmArguments(Serializable):
    timeslot: int = field(metadata={'codec': VarInt64})
    service_id: int = field(metadata={'codec': VarInt64})
    operands_length: int = field(metadata={'codec': VarInt64})


@dataclass
class IsAuthorizedPvmArguments(Serializable):
    core_index: int = field(metadata={'codec': U16})


@dataclass
class RefinePvmArguments(Serializable):
    core_index: int = field(metadata={'codec': VarInt64})  # GP-0.8.0-eq:B.5 c
    work_item_index: int = field(metadata={'codec': VarInt64})  # GP-0.8.0-eq:B.5 i
    service_id: int = field(metadata={'codec': VarInt64})  # GP-0.8.0-eq:B.5 w_s
    payload_blob: bytes = field(metadata={'codec': Bytes}) # GP-0.8.0-eq:B.5 w_y
    work_package_hash: bytes = field(metadata={'codec': H256}) # GP-0.8.0-eq:B.5 H(p)


@dataclass
class IntegratedPVM:
    """GP-0.8.1-eq:B.4 (I) | Inner PVM instance."""

    code: PVMCode  # p
    memory: PVMMemory  # u
    program_counter: int  # i
    module_handle: int  # h, reserved while an instance holds it
    gas_paid: bool = False  # Whether the current basic block's gas was paid.


@dataclass
class RefineInvocationContext(InvocationContext):
    """GP-0.8.1-eq:B.18 | The machine, module, and export collections."""

    inner_pvm_lookup: Dict[int, IntegratedPVM]  # m
    export_segments: List[bytes]  # e
    compiled_modules: Dict[int, PVMCode] = field(default_factory=dict)  # c
