"""Binary archive types for the fuzzer's numbered refinement traces."""

from dataclasses import dataclass, field

from jamcodec.mixins import Serializable
from jamcodec.types import H256, Option, String, Vec

from pyjamaz.fuzzer.v1.types import RefineBundle
from pyjamaz.models.common import WorkReport


@dataclass
class TraceRefineResult(Serializable):
    ok: WorkReport | None = field(default=None, metadata={'codec': WorkReport.to_codec_def()})
    err: str | None = field(default=None, metadata={'codec': String})

    _codec_enum = True


@dataclass
class TraceRefineCase(Serializable):
    request: RefineBundle = field(metadata={'codec': RefineBundle.to_codec_def()})
    expected: TraceRefineResult = field(metadata={'codec': TraceRefineResult.to_codec_def()})
    invalid_change: str | None = field(default=None, metadata={'codec': Option(String)})


@dataclass
class TraceRefine(Serializable):
    """The refinement requests and expected responses at one block's posterior state."""

    anchor: bytes = field(metadata={'codec': H256})
    cases: list[TraceRefineCase] = field(metadata={'codec': Vec(TraceRefineCase.to_codec_def())})
