import typing
from base64 import b32encode
from dataclasses import dataclass, field
import socket
from typing import List, Dict
import ipaddress

from jamcodec.base import JamBytes
from jamcodec.exceptions import RemainingScaleBytesNotEmptyException
from jamcodec.mixins import Serializable
from jamcodec.types import H256, Array, U8, U32, Bytes, Null, U64, Vec, U16, Map, VarInt64, String, Bool, H512

from pyjamaz.exceptions import BlockValidationError, ProcessWorkpackageError
from pyjamaz.graypaper_constants import (
    EC_SEGMENT_SIZE, MAXIMUM_NUMBER_EXPORTS_WORK_PACKAGE, MAXIMUM_NUMBER_EXTRINSICS_WORK_PACKAGE,
    MAXIMUM_SIZE_AUDITABLE_BUNDLE, SIZE_TRANSFER_MEMO, VALIDATOR_COUNT,
)
from pyjamaz.hashing import blake2b_256_hash
# from pyjamaz.models.block import Credential, Guarantee
from pyjamaz.pvm.constants import ExitCondition, ExitReason
from pyjamaz.utils import base64_encode

if typing.TYPE_CHECKING:
    from pyjamaz.models.state import ServicesState


@dataclass
class ValidatorData(Serializable):
    """
    GP-0.8.0-eq:6.7,6.9 (blackboard_K, blackboard_B_336) | Collection of validator keys and metadata.

    Attributes
    ----------

    bandersnatch: H256
        GP-0.8.0-eq:6.10 (k_b | blackboard_H_~) | A validator's Bandersnatch key.
    ed25519: H256
        GP-0.8.0-eq:6.11 (k_e | blackboard_H_-) | A validator's Edwards 25519 key.
    bls: H256
        GP-0.8.0-eq:6.12 (k_l | blackboard_B_BLS) | A validator's BLS key.
    metadata: H256
        GP-0.8.0-eq:6.13 (k_m | blackboard_B_128) | Metadata for arbitrary data storage.
    """
    bandersnatch: bytes = field(metadata={'codec': H256})
    ed25519: bytes = field(metadata={'codec': H256})
    bls: bytes = field(metadata={'codec': Array(U8, 144)})
    metadata: bytes = field(metadata={'codec': Array(U8, 128)})

    def get_metadata_ipaddress(self) -> str:
        """
        Extracts the IP address from the validator metadata

        Returns
        -------
        str
        """
        if self.metadata[4:16] == bytes(12):
            return str(ipaddress.IPv4Address(bytes(self.metadata[:4])))
        else:
            return socket.inet_ntop(socket.AF_INET6, self.metadata[:16])

    def get_metadata_port(self) -> int:
        """
        Extracts the port number from the validator metadata
        Returns
        -------
        int
        """
        return int.from_bytes(self.metadata[16:18], byteorder='little')

    def get_connection_dns(self) -> str:
        dns = b32encode(self.ed25519)
        return f"e{dns}@{self.get_metadata_ipaddress()}:{self.get_metadata_port()}"


@dataclass
class RefinementContext(Serializable):
    """
    GP-0.8.1-eq:11.4 (blackboard_C) | A refinement context describes the context of the chain at the point that the
    report's corresponding work-package was evaluated.

    Attributes
    ----------
    anchor: H256
        GP-0.8.1-eq:11.4 (a) | The anchor header hash.
    anchor_slot: U32
        GP-0.8.1-eq:11.4 (n) | The anchor header's timeslot.
    state_root: H256
        GP-0.8.1-eq:11.4 (s) | The anchor block's posterior state root.
    beefy_root: H256
        GP-0.8.1-eq:11.4 (b) | The anchor block's posterior BEEFY root.
    lookup_anchor: H256
        GP-0.8.1-eq:11.4 (l) | The lookup-anchor header hash.
    lookup_anchor_slot: U32
        GP-0.8.1-eq:11.4 (t) | The lookup-anchor header's timeslot.
    lookup_anchor_state_root: H256
        GP-0.8.1-eq:11.4 (r) | The lookup-anchor block's posterior state root.
    prerequisites: Vec(H256)
        GP-0.8.1-eq:11.4 (bold_p) | Hashes of prerequisite work-packages.
    """
    anchor: bytes = field(metadata={'codec': H256})
    # GP-0.8.1-eq:C.27: the anchor slot is committed before its roots.
    anchor_slot: int = field(metadata={'codec': U32}, default=0, kw_only=True)
    state_root: bytes = field(metadata={'codec': H256})
    beefy_root: bytes = field(metadata={'codec': H256})
    lookup_anchor: bytes = field(metadata={'codec': H256})
    lookup_anchor_slot: int = field(metadata={'codec': U32})
    lookup_anchor_state_root: bytes = field(metadata={'codec': H256}, default=bytes(32), kw_only=True)
    prerequisites: List[bytes] = field(metadata={'codec': Vec(H256)})


@dataclass
class Preimage:
    metadata: bytes
    metadata_version: int
    program_name: str
    program_version: str
    program_license: str
    program_authors: List[str]
    serialized_program: bytes

    @classmethod
    def extract(cls, data: bytes) -> "Preimage":
        jam_bytes = JamBytes(data)
        metadata = b''
        try:
            metadata = Bytes.decode(jam_bytes)
            metadata_bytes = JamBytes(metadata)
            metadata_version = U8.decode(metadata_bytes)
            program_name = String.decode(metadata_bytes)
            program_version = String.decode(metadata_bytes)
            program_license = String.decode(metadata_bytes)
            program_authors = Vec(String).decode(metadata_bytes)
        except Exception:
            metadata_version = 0
            # GP metadata is an opaque blob; its display name need not be UTF-8.
            program_name = metadata.decode("utf-8", errors="replace")
            program_license = ''
            program_authors = []
            program_version = ''

        return Preimage(
            metadata=metadata,
            metadata_version=metadata_version,
            program_name=program_name,
            program_version=program_version,
            program_license=program_license,
            program_authors=program_authors,
            serialized_program=jam_bytes.get_remaining_bytes(),
        )



@dataclass
class WorkItemExtrinsic(Serializable):
    """
    GP-0.8.0-eq:14.3 (bold_x) | A sequence of blob hashes and lengths.

    Attributes
    ----------
    hash: H256
        GP-0.8.0-eq:14.3 (blackboard_H) | Blob hashes.
    len: U32
        GP-0.8.0-eq:14.3 (blackboard_N type derived from encoding appendix) | Extrinsic blob length.
    """
    hash: bytes = field(metadata={'codec': H256})
    len: int = field(metadata={'codec': U32})

    @classmethod
    def from_blob(cls, blob: bytes) -> "WorkItemExtrinsic":
        return WorkItemExtrinsic(
            hash=blake2b_256_hash(blob),
            len=len(blob)
        )


@dataclass
class ImportSegment(Serializable):
    """
    GP-0.8.0-eq:14.3 (bold_i) | Imported data segments consisting of the root of the segment tree and the index into it.

    Attributes
    ----------
    tree_root: H256
        GP-0.8.0-eq:14.3 (blackboard_H) | Root of the segment tree.
    index: U16
        GP-0.8.0-eq:14.3 (blackboard_N type derived from encoding appendix) | Index into the segment tree.
    """
    WORK_PACKAGE_HASH_FLAG: typing.ClassVar[int] = 1 << 15
    SEGMENT_INDEX_MASK: typing.ClassVar[int] = WORK_PACKAGE_HASH_FLAG - 1

    tree_root: bytes = field(metadata={'codec': H256})
    index: int = field(metadata={'codec': U16})

    @property
    def is_work_package_hash(self) -> bool:
        """Whether ``tree_root`` is the tagged work-package-hash variant."""
        return bool(self.index & self.WORK_PACKAGE_HASH_FLAG)

    @property
    def segment_index(self) -> int:
        """The logical export index after removing C.37's discriminator."""
        return self.index & self.SEGMENT_INDEX_MASK

    @classmethod
    def from_segment_root(cls, segment_root: bytes, index: int) -> "ImportSegment":
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < cls.WORK_PACKAGE_HASH_FLAG:
            raise ValueError("import segment index must fit in u15")
        return cls(tree_root=bytes(segment_root), index=index)

    @classmethod
    def from_work_package_hash(cls, work_package_hash: bytes, index: int) -> "ImportSegment":
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < cls.WORK_PACKAGE_HASH_FLAG:
            raise ValueError("import segment index must fit in u15")
        return cls(
            tree_root=bytes(work_package_hash),
            index=index | cls.WORK_PACKAGE_HASH_FLAG,
        )


@dataclass
class WorkItem(Serializable):
    """
    GP-0.8.0-eq:14.3 (blackboard_W) | Work item.

    Attributes
    ----------
    service: U32
        GP-0.8.0-eq:14.3 (s) | The index of a service to which it relates.
    code_hash: H256
        GP-0.8.0-eq:14.3 (c) | The hash of the code  of the service at the time of being reported.
    refine_gas_limit: U64
        GP-0.8.0-eq:14.3 (g) | The gas limit.
    accumulate_gas_limit: U64
        GP-0.8.0-eq:14.3 (a) | The gas limit.
    export_count: U16
        GP-0.8.0-eq:14.3 (e) | The number of data segments exported by this work item.
    payload: Bytes
        GP-0.8.0-eq:14.3 (bold_y) | A payload blob.
    import_segments: Vec(ImportSegment)
        GP-0.8.0-eq:14.3 (bold_i) | Imported data segments.
    extrinsic: Vec(WorkItemExtrinsic)
        GP-0.8.0-eq:14.3 (bold_x) | A sequence of blob hashes and lengths.
    """
    service: int = field(metadata={'codec': U32})
    code_hash: bytes = field(metadata={'codec': H256})
    refine_gas_limit: int = field(metadata={'codec': U64})
    accumulate_gas_limit: int = field(metadata={'codec': U64})
    export_count: int = field(metadata={'codec': U16})
    payload: bytes = field(metadata={'codec': Bytes})
    import_segments: List[ImportSegment] = field(metadata={'codec': Vec(ImportSegment.to_codec_def())})
    extrinsic: List[WorkItemExtrinsic] = field(metadata={'codec': Vec(WorkItemExtrinsic.to_codec_def())})

    def add_extrinsic(self, extrinsic_data: bytes):
        self.extrinsic.append(WorkItemExtrinsic(hash=blake2b_256_hash(extrinsic_data), len=len(extrinsic_data)))


@dataclass
class WorkPackage(Serializable):
    """
    GP-0.8.0-eq:14.2 (blackboard_P) | Work package.

    Attributes
    ----------
    auth_code_host: U32
        GP-0.8.0-eq:14.2 (h) | Index of the service which hosts the authorization code.
    auth_code_hash: H256
        GP-0.8.0-eq:14.2 (u) | The authorization code hash.
    context: pyjamaz.models.common.RefinementContext
        GP-0.8.0-eq:14.2 (bold_c) | The refinement context.
    authorization: Bytes
        GP-0.8.0-eq:14.2 (bold_j) | Authorization token blob.
    authorizer_config: bytes
        GP-0.8.0-eq:14.2 (bold_f) | A parameterization blob.
    items: Vec(WorkItem)
        GP-0.8.0-eq:14.2 (bold_w) | A sequence of work items.
    """
    auth_code_host: int = field(metadata={'codec': U32})
    auth_code_hash: bytes = field(metadata={'codec': H256})
    context: RefinementContext = field(metadata={'codec': RefinementContext.to_codec_def()})
    authorization: bytes = field(metadata={'codec': Bytes})
    authorizer_config: bytes = field(metadata={'codec': Bytes})
    items: List[WorkItem] = field(metadata={'codec': Vec(WorkItem.to_codec_def())}) # TODO min 1, max constant_I (16)

    #TODO: implement contraints as mentioned in GP-0.8.0-eq:14.5,14.6,14.8

    def hash(self) -> bytes:
        return blake2b_256_hash(self.to_jam_bytes().to_bytes())

    def authorizer_hash(self) -> bytes:
        """
        GP-0.8.1-eq:14.12 | p_a = H(p_u ++ p_f).
        """
        return blake2b_256_hash(self.auth_code_hash + self.authorizer_config)

    @property
    def authorization_metadata(self) -> str | None:
        """Return the program name extracted from the authorizer's metadata, if available."""
        return getattr(self, '_authorization_metadata', None)

    @authorization_metadata.setter
    def authorization_metadata(self, value: str | None) -> None:
        setattr(self, '_authorization_metadata', value)

    @property
    def authorization_code(self) -> bytes | None:
        """GP-0.8.1-eq:14.12 | Return the full authorization program blob from the historical lookup."""
        return getattr(self, '_authorization_code', None)

    def set_authorization_code(self, services_state: 'ServicesState') -> None:
        """GP-0.8.1-eq:14.12 | Load the authorizer code from the host service at the lookup-anchor slot.

        The authorization code hash identifies the preimage.
        GP-0.8.1-section:B.1 | Store the full blob for invocation and extract its
        program name for diagnostics. A missing preimage clears both values.
        """
        # A reused package must not retain code from another historical state.
        setattr(self, '_authorization_code', None)
        self.authorization_metadata = None
        preimage_blob = services_state.historical_preimage_lookup(
            service_account_id=self.auth_code_host,
            timeslot=self.context.lookup_anchor_slot,
            preimage_hash=self.auth_code_hash
        )
        if preimage_blob is not None:
            self._authorization_code = preimage_blob
            self.authorization_metadata = Preimage.extract(preimage_blob).program_name

    def add_work_item(self, work_item: WorkItem) -> None:
        # Check contraints
        if sum([len(w.extrinsic) for w in self.items + [work_item]]) > MAXIMUM_NUMBER_EXTRINSICS_WORK_PACKAGE:
            raise BlockValidationError(f"Too many extrinsics in this work package (max {MAXIMUM_NUMBER_EXTRINSICS_WORK_PACKAGE})")
        self.items.append(work_item)


@dataclass
class WorkPackageBundle(Serializable):
    """GP-0.8.1-eq:14.17 (B) | A work package and its auditable data.

    Each justification_data entry contains the concatenated hashes of one
    import segment's Merkle proof.
    """

    work_package: WorkPackage = field(metadata={'codec': WorkPackage.to_codec_def()})
    extrinsic_data: List[bytes] = field(metadata={'codec': Vec(Bytes)})
    imported_segments: List[bytes] = field(metadata={'codec': Vec(Bytes)})
    justification_data: List[bytes] = field(metadata={'codec': Vec(Bytes)})

    @property
    def justifications(self) -> List[List[bytes]]:
        """GP-0.8.1-eq:14.16 (J_l) | Split each import justification into hashes."""
        hash_size = H256.byte_count
        return [
            [proof[offset:offset + hash_size] for offset in range(0, len(proof), hash_size)]
            for proof in self.justification_data
        ]

    def to_bytes(self) -> bytes:
        """GP-0.8.1-eq:14.17 (B) | Encode the auditable work-package bundle."""
        parts = [
            self.work_package.to_jam_bytes().to_bytes(),
            *self.extrinsic_data,
            *self.imported_segments,
        ]
        for proof in self.justification_data:
            length, remainder = divmod(len(proof), H256.byte_count)
            if remainder:
                raise ValueError("import justification contains an incomplete hash")
            parts.extend((VarInt64.encode(length).to_bytes(), proof))
        return b''.join(parts)

    @classmethod
    def from_bytes(cls, raw: bytes) -> "WorkPackageBundle":
        """GP-0.8.1-eq:14.17 (B) | Decode the auditable work-package bundle.

        The work-item manifests supply the extrinsic lengths and the number of
        import segments and justifications.
        """
        try:
            if len(raw) > MAXIMUM_SIZE_AUDITABLE_BUNDLE:
                raise ValueError("encoded bundle exceeds its limit")
            stream = JamBytes(raw)
            package = WorkPackage.from_jam_bytes(stream)
            extrinsics = [
                bytes(stream.get_next_bytes(entry.len))
                for item in package.items for entry in item.extrinsic
            ]
            import_count = sum(len(item.import_segments) for item in package.items)
            segments = [bytes(stream.get_next_bytes(EC_SEGMENT_SIZE)) for _ in range(import_count)]
            justifications = []
            max_proof_length = (MAXIMUM_NUMBER_EXPORTS_WORK_PACKAGE - 1).bit_length()
            for _ in range(import_count):
                length = VarInt64.decode(stream)
                if length > max_proof_length:
                    raise ValueError("import justification exceeds its maximum length")
                justifications.append(bytes(stream.get_next_bytes(length * H256.byte_count)))
            bundle = cls(package, extrinsics, segments, justifications)
            if stream.get_remaining_length() or bundle.to_bytes() != raw:
                raise ValueError("noncanonical encoding or trailing bytes")
            return bundle
        except (RemainingScaleBytesNotEmptyException, ValueError) as exc:
            raise ProcessWorkpackageError(f"Malformed work-package bundle: {exc}") from exc


@dataclass
class BlockDesc(Serializable):
    slot: int = field(metadata={'codec': U32})
    header_hash: bytes = field(metadata={'codec': H256})

    def serialize(self) -> dict:
        return {
            "slot": self.slot,
            "header_hash": base64_encode(self.header_hash)
        }


@dataclass
class WorkPackageReportableStatus(Serializable):
    remaining_blocks: int = field(metadata={'codec': U16})


@dataclass
class WorkPackageReportedStatus(Serializable):
    reported_in: BlockDesc = field(metadata={'codec': BlockDesc.to_codec_def()})
    core: int = field(metadata={'codec': U16})
    report_hash: bytes = field(metadata={'codec': H256})

    def serialize(self) -> dict:
        return {
            "reported_in": self.reported_in.serialize(),
            "core": self.core,
            "report_hash": base64_encode(self.report_hash)
        }



@dataclass
class WorkPackageReadyStatus(Serializable):
    reported_in: BlockDesc = field(metadata={'codec': BlockDesc.to_codec_def()})
    core: int = field(metadata={'codec': U16})
    report_hash: bytes = field(metadata={'codec': H256})
    ready_in: BlockDesc = field(metadata={'codec': BlockDesc.to_codec_def()})


    def serialize(self) -> dict:
        return {
            "reported_in": self.reported_in.serialize(),
            "core": self.core,
            "report_hash": base64_encode(self.report_hash),
            "ready_in": self.ready_in.serialize()
        }

@dataclass
class WorkPackageStatus(Serializable):
    Reportable: WorkPackageReportableStatus = field(default=None, metadata={'codec': WorkPackageReportableStatus.to_codec_def()})
    Reported: WorkPackageReportedStatus = field(default=None, metadata={'codec': WorkPackageReportedStatus.to_codec_def()})
    Ready: WorkPackageReadyStatus = field(default=None, metadata={'codec': WorkPackageReadyStatus.to_codec_def()})
    Failed: str = field(default=None, metadata={'codec': String})
    Reporting: bool = field(default=None, metadata={'codec': Bool})

    _codec_enum = True

    def to_json(self) -> dict:
        value = self.enum_value()[1]
        if not isinstance(value, (str, bool)):
            value = value.serialize()
        return {self.enum_value()[0]: value}




@dataclass
class WorkExecResult(Serializable):
    """
    GP-0.8.0-eq:11.6,11.7 (function_O = blackboard_E u blackboard_B) | Work result output or error of the execution of the code in the refine stage.
    Either a byte sequence in case it was successful or one of the possible errors

    Attributes
    ----------
    ok: Bytes
        GP-0.8.0-eq:11.6 (blackboard_B) | The index of a service whose state is to be altered and thus whose refine
        code was already executed.
    out_of_gas: None
        GP-0.8.0-eq:11.7 (sign_INFINITY) | Out of gas error.
    panic: None
        GP-0.8.0-eq:11.7 (sign_LIGHTNING) | Panic error.
    bad_exports: None
        GP-0.8.0-eq:11.7 (sign_CIRCLED_CIRCLE) | Bad exports error.
    digest_oversize: None
        GP-0.8.0-eq:11.7 (sign_CIRCLED_DASH) | Digest oversize error.
    bad_code: None
        GP-0.8.0-eq:11.7 (BAD) | Bad code error.
    code_oversize: None
        GP-0.8.0-eq:11.7 (BIG) | Code oversize error.
    """
    # TODO: JSON labels for out_of_gas (out-of-gas), bad_code (bad-code) and code_oversize (code-oversize) don't match
    ok: typing.Optional[bytes] = field(default=None, metadata={'codec': Bytes})
    out_of_gas: typing.Optional[bool] = field(default=None, metadata={'codec': Null})
    panic: typing.Optional[bool] = field(default=None, metadata={'codec': Null})
    bad_exports: typing.Optional[bool] = field(default=None, metadata={'codec': Null})
    digest_oversize: typing.Optional[bool] = field(default=None, metadata={'codec': Null})
    bad_code: typing.Optional[bool] = field(default=None, metadata={'codec': Null})
    code_oversize: typing.Optional[bool] = field(default=None, metadata={'codec': Null})

    _codec_enum = True

    @classmethod
    def from_exit_condition(cls, exit_condition: ExitCondition) -> "WorkExecResult":
        work_exec_result = WorkExecResult()

        if exit_condition.reason == ExitReason.out_of_gas:
            work_exec_result.out_of_gas = True
        elif exit_condition.reason == ExitReason.panic:
            work_exec_result.panic = True
        elif exit_condition.reason == ExitReason.halt:
            work_exec_result.ok = exit_condition.value
        else:
            raise ValueError(f"Unsupported exit reason {exit_condition.reason}")
        return work_exec_result


@dataclass
class RefineLoad(Serializable):
    """
    GP-0.8.0-eq:11.6 (blackboard_D) | Part of a work result (todo: integrate with WorkResult?)

    Attributes
    ----------
    gas_used: VarInt64
        GP-0.8.0-eq:11.6 (u)
    imports: VarInt64
        GP-0.8.0-eq:11.6 (i)
    extrinsic_count: VarInt64
        GP-0.8.0-eq:11.6 (x)
    extrinsic_size: VarInt64
        GP-0.8.0-eq:11.6 (z)
    exports: VarInt64
        GP-0.8.0-eq:11.6 (e)
    """
    gas_used: int = field(metadata={'codec': VarInt64})
    imports: int = field(metadata={'codec': VarInt64})
    extrinsic_count: int = field(metadata={'codec': VarInt64})
    extrinsic_size: int = field(metadata={'codec': VarInt64})
    exports: int = field(metadata={'codec': VarInt64})


@dataclass
class WorkDigest(Serializable):
    """
    GP-0.8.0-eq:11.6 (blackboard_D) | A work digest is the data conduit by which services' states may be altered
    through the computation done within a work-package.

    Attributes
    ----------
    service_id: U32
        GP-0.8.0-eq:11.6 (s) | The index of a service whose state is to be altered and thus whose refine code was
        already executed.
    code_hash: H256
        GP-0.8.0-eq:11.6 (c) | The hash of the code of the service at the time of being reported.
    payload_hash: H256
        GP-0.8.0-eq:11.6 (y) | The hash of the payload within the work item which was executed in the refine stage to
        give this result.
    accumulate_gas: U64
        GP-0.8.0-eq:11.6 (g) | The accumulation gas limit.
    result: WorkExecResult
        GP-0.8.0-eq:11.6 (bold_l) | Output or error of the execution of the code.
    refine_load: RefineLoad
        GP-0.8.0-eq:11.6 (bold_l) | Integrate RefineLoad for attributes: u, i, x, z, & e
    """
    # TODO: Integrate RefineLoad for attributes: u, i, x, z, & e
    service_id: int = field(metadata={'codec': U32})
    code_hash: bytes = field(metadata={'codec': H256})
    payload_hash: bytes = field(metadata={'codec': H256})
    accumulate_gas: int = field(metadata={'codec': U64})
    result: WorkExecResult = field(metadata={'codec': WorkExecResult.to_codec_def()})
    refine_load: RefineLoad = field(metadata={'codec': RefineLoad.to_codec_def()})

    @classmethod
    def from_work_item(cls, work_item: WorkItem, result: WorkExecResult, gas_used: int) -> "WorkDigest":
        """
        GP-0.8.1-eq:14.11 | C(w, result, gas_used) -> work digest.
        """
        # Rename to WorkDigest
        return cls(
            service_id=work_item.service,
            code_hash=work_item.code_hash,
            payload_hash=blake2b_256_hash(work_item.payload),
            accumulate_gas=work_item.accumulate_gas_limit,
            result=result,
            refine_load=RefineLoad(
                gas_used=gas_used,
                imports=len(work_item.import_segments),
                exports=work_item.export_count,
                extrinsic_count=len(work_item.extrinsic),
                extrinsic_size=sum([x.len for x in work_item.extrinsic])
            )
        )


@dataclass
class WorkPackageSpec(Serializable):
    """
    GP-0.8.0-eq:11.5 (blackboard_Y) | Availability specifications are used to ensure correct reconstruction and
    auditing the purported ramifications of any reported work-package.

    Attributes
    ----------
    hash: H256
        GP-0.8.0-eq:11.5 (p) | The work-package hash.
    length: U32
        GP-0.8.0-eq:11.5 (l) | The work bundle length.
    erasure_root: H256
        GP-0.8.0-eq:11.5 (u) | The erasure-root.
    exports_root: H256
        GP-0.8.0-eq:11.5 (e) | The segment-root.
    exports_count: U16
        GP-0.8.0-eq:11.5 (n) | The segment-count.
    """
    hash: bytes = field(metadata={'codec': H256})
    length: int = field(metadata={'codec': U32})
    erasure_root: bytes = field(metadata={'codec': H256})
    # GP-0.8.0-eq:C.27: immutable size of the assuring validator set.
    erasure_shards: int = field(metadata={'codec': U16}, default=VALIDATOR_COUNT, kw_only=True)
    exports_root: bytes = field(metadata={'codec': H256})
    exports_count: int = field(metadata={'codec': U16})





@dataclass
class WorkReport(Serializable):
    """
    GP-0.8.0-eq:11.2 (blackboard_R) | A work report comprises several work outputs.

    Attributes
    ----------
    package_spec: WorkPackageSpec
        GP-0.8.0-eq:11.2 (s) | The work package specification.
    context: RefinementContext
        GP-0.8.0-eq:11.2 (bold_c) | The refinement context.
    core_index: VarInt64
        GP-0.8.0-eq:11.2 (c) | The core-index.
    authorizer_hash: H256
        GP-0.8.0-eq:11.2 (a) | The authorizer hash.
    auth_gas_used: VarInt64
        GP-0.8.0-eq:11.2 (g)
    auth_output: Bytes
        GP-0.8.0-eq:11.2 (bold_t) | The output.
    segment_root_lookup: Map(H256, H256)
        GP-0.8.0-eq:11.2 (bold_l) | The segment root lookup dictionary.
    results: Vec(WorkDigest)
        GP-0.8.0-eq:11.2 (bold_d) | The results of the evaluation of each of the items in the work package.
    """
    package_spec: WorkPackageSpec = field(metadata={'codec': WorkPackageSpec.to_codec_def()})
    context: RefinementContext = field(metadata={'codec': RefinementContext.to_codec_def()})
    core_index: int = field(metadata={'codec': VarInt64})
    authorizer_hash: bytes = field(metadata={'codec': H256})
    auth_gas_used: int = field(metadata={'codec': VarInt64})
    auth_output: bytes = field(metadata={'codec': Bytes})
    segment_root_lookup: Dict[bytes, bytes] = field(metadata={'codec': Map(H256, H256)})
    results: List[WorkDigest] = field(metadata={'codec': Vec(WorkDigest.to_codec_def())})

    def dependency_count(self) -> int:
        """
        Returns the sum of segment-root lookups and prerequisites

        Returns
        -------
        int
        """
        return len(self.segment_root_lookup) + len(self.context.prerequisites)

    def hash(self) -> bytes:
        return blake2b_256_hash(self.to_jam_bytes().to_bytes())



@dataclass
class Credential(Serializable):
    """
    GP-0.8.0-eq:11.24 (a) | Single item in the signatures attribute of a guarantee comprising a validator index and its
    Ed25519 signature.

    Attributes
    ----------
    validator_index: U16
        GP-0.8.0-eq:11.24 (blackboard_N_V) | A validator index.
    signature: H512
        GP-0.8.0-eq:11.24 (blackboard_V_-) | A valid Ed25519 signature corresponding to the validator index.
    """
    validator_index: int = field(metadata={'codec': U16})
    signature: bytes = field(metadata={'codec': H512})


@dataclass
class Guarantee(Serializable):
    """
    GP-0.8.0-eq:11.24 (blackboard_G) | Single item in the guarantees extrinsic. Report of newly completed workload whose
    accuracy is guaranteed by specific validators.

    Attributes
    ----------
    report: pyjamaz.models.common.WorkReport
        GP-0.8.0-eq:11.24 (bold_r) | A work report.
    slot: U32
        GP-0.8.0-eq:11.24 (t) | A timeslot.
    signatures: Vec(Credential)
        GP-0.8.0-eq:11.24 (a) | A set of credentials.
    """
    report: WorkReport = field(metadata={'codec': WorkReport.to_codec_def()})
    slot: int = field(metadata={'codec': U32})
    # Todo: consider renaming to 'credentials'
    signatures: List[Credential] = field(metadata={'codec': Vec(Credential.to_codec_def())})



@dataclass
class Assurance(Serializable):
    """
    GP-0.8.0-eq:11.1 (ρ[C]) | An assurance for a single core.

    Attributes
    ----------
    report: WorkReport
        GP-0.8.0-eq:11.1 (bold_r) | A work report.
    timeout: U32
        GP-0.8.0-eq:11.1 (t) | A timeslot.
    """
    guarantee: Guarantee = field(metadata={'codec': Guarantee.to_codec_def()})
    registered_slot: int = field(metadata={'codec': U32})

    @property
    def report(self) -> WorkReport:
        return self.guarantee.report

    @property
    def timeout(self) -> int:
        return self.registered_slot


@dataclass
class TicketBody(Serializable):
    # y
    id: bytes = field(metadata={'codec': H256})
    # e
    attempt: int = field(metadata={'codec': U8})


@dataclass
class AccumulationOperand(Serializable):
    """
    GP-0.8.0-eq:12.13 (blackboard_U) | Operand to the PVM accumulation function.

    Attributes
    ----------
    work_report_hash: H256
        GP-0.8.0-eq:12.13 (p) | [description].
    work_report_exports_root: H256
        GP-0.8.0-eq:12.13 (e) | [description].
    work_report_authorizer_hash: H256
        GP-0.8.0-eq:12.13 (a) | [description].
    work_result_payload_hash: H256
        GP-0.8.0-eq:12.13 (y) | [description].
    work_result_gas_limit: VarInt64
        GP-0.8.0-eq:12.13 (g) | [description].
    work_exec_result: WorkExecResult
        GP-0.8.0-eq:12.13 (bold_l) | [description].
    work_report_auth_output: Bytes
        GP-0.8.0-eq:12.13 (bold_t) | [description].
    """
    # TODO: check order of work_exec_result & work_report_auth_output (swapped in 0.7.0)
    work_report_hash: bytes = field(metadata={'codec': H256})
    work_report_exports_root: bytes = field(metadata={'codec': H256})
    work_report_authorizer_hash: bytes = field(metadata={'codec': H256})
    work_result_payload_hash: bytes = field(metadata={'codec': H256})
    work_result_gas_limit: int = field(metadata={'codec': VarInt64})
    work_exec_result: WorkExecResult = field(metadata={'codec': WorkExecResult.to_codec_def()})
    work_report_auth_output: bytes = field(metadata={'codec': Bytes})


@dataclass
class DeferredTransfer(Serializable):
    """
    GP-0.8.1-eq:12.14 | A single deferred transfer.

    Attributes
    ----------
    sender: U32
        GP-0.8.1-eq:12.14 (s) | Sender of a deferred transfer.
    receiver: U32
        GP-0.8.1-eq:12.14 (d) | Receiver of a deferred transfer (destination).
    to_supervisor_balance: Bool
        GP-0.8.1-eq:12.14,C.36 (u) | Whether the receiver's protected balance is credited.
    amount: U64
        GP-0.8.1-eq:12.14 (a) | Balance to be transferred (amount) of the deferred transfer.
    memo: Array(U8, SIZE_TRANSFER_MEMO)
        GP-0.8.1-eq:12.14 (m) | Constant length memo blob of the deferred transfer.
    gas_limit: U64
        GP-0.8.1-eq:12.14 (g) | Gas limit of the deferred transfer.
    """
    sender: int = field(metadata={'codec': U32})
    receiver: int = field(metadata={'codec': U32})
    to_supervisor_balance: bool = field(metadata={'codec': Bool()}, default=False, kw_only=True)
    amount: int = field(metadata={'codec': U64})
    memo: bytes = field(metadata={'codec': Array(U8, SIZE_TRANSFER_MEMO)})
    gas_limit: int = field(metadata={'codec': U64})


@dataclass
class AccumulationInput(Serializable):
    """
    GP-0.8.0-eq:B.9 (blackboard_U union blackboard_X)
    """
    accumulation_operand: AccumulationOperand = field(default=None, metadata={'codec': AccumulationOperand.to_codec_def()})
    deferred_transfer: DeferredTransfer = field(default=None, metadata={'codec': DeferredTransfer.to_codec_def()})

    _codec_enum = True

