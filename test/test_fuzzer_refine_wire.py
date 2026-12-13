import asyncio
from pathlib import Path

from pyjamaz.availability import BundleData
from pyjamaz.fuzzer.v1.types import FuzzerMessage
from pyjamaz.models.common import WorkPackageBundle


def test_refine_bundle_decodes_published_fuzzer_request():
    # Case 0 of the published trace, copied as raw RefineBundle bytes from [33:5599].
    # https://github.com/jam-conformance/jam-fuzzing/blob/1d163bf83dbdc9f49c97163b40a0f9a7273c4b8d/reports/0.8.1-refine/traces/1797088979_6093/00000046.refine.bin
    fixture = Path(__file__).parent / 'fixtures/fuzzer/1797088979_6093-00000046-case-0.refine-request.bin'
    payload = b'\x06' + fixture.read_bytes()
    frame = len(payload).to_bytes(4, 'little') + payload

    async def decode():
        reader = asyncio.StreamReader()
        reader.feed_data(frame)
        reader.feed_eof()
        return await FuzzerMessage.fuzzer_decode(reader)

    message = asyncio.run(decode())
    request = message.refine_bundle
    assert request is not None
    assert request.core_index == 0
    assert request.segment_root_lookup == {}
    assert request.erasure_shards == 51
    assert len(request.bundle) == 5559
    assert message.fuzzer_encode() == frame

    bundle = WorkPackageBundle.from_bytes(request.bundle)
    package = bundle.work_package
    assert package.hash().hex() == 'dc51cd3e88f09e449d2c1d534d5bb9107f47f713cf1491ca489548e2796b916d'
    assert len(bundle.extrinsic_data) == 9
    assert len(bundle.imported_segments) == 1
    assert [len(path) for path in bundle.justifications] == [2]
    data = BundleData.from_bundle(bundle)
    assert data.assemble_bundle(package, request.segment_root_lookup) == request.bundle
