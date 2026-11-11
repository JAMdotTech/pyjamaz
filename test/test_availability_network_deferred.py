"""Local availability stays usable while JAMNP-S is parked on az-jamnps."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from pyjamaz.availability import DataUnavailable, ImportedSegment
from pyjamaz.merkle import ConstantDepthMerkleTree
from pyjamaz.models.app import D3LEntry
from pyjamaz.models.common import ImportSegment
from pyjamaz.runtime.availability import AvailabilityRuntime
from test.test_availability_lifecycle import source_data
from test.test_local_availability_fixes import local_runtime
from test.test_runtime_refinement import package, runtime, submit


def test_start_only_schedules_local_metadata_backfill(source_data):
    availability, _, _, _ = local_runtime(source_data)
    task_group = Mock()
    availability.start(task_group)
    task_group.start_soon.assert_called_once_with(availability._backfill_worker)


@pytest.mark.parametrize('route', ['individual', 'complete'])
def test_local_imports_still_work_without_peer_acquisition(source_data, route):
    availability, source, _, exports = local_runtime(source_data)
    imported = ImportedSegment(exports[0], ())
    if route == 'individual':
        availability.store.store_import(source.spec.exports_root, 0, imported)
    else:
        availability.store.store_segments(D3LEntry(source.spec.exports_root, exports))
    assert asyncio.run(availability.acquire_import(source.spec.exports_root, 0)) == imported


def test_retained_assigned_row_remains_ready(source_data):
    availability, source, artifacts, _ = local_runtime(source_data)
    availability.store.store_validator_shard(source.spec, artifacts.shards[0])
    asyncio.run(availability.acquire_assigned(source))
    assert availability.assigned_ready(source)


@pytest.mark.parametrize('operation', ['import', 'assigned'])
def test_missing_data_never_calls_the_transport(source_data, operation):
    availability, source, _, _ = local_runtime(source_data)
    request = AsyncMock(side_effect=AssertionError('networking must remain deferred'))
    availability.app.protocol = SimpleNamespace(
        request_segments=request, request_segment_shards=request, request_validator_shard=request,
    )
    before = availability.store.storage_engine.as_dict()
    call = (availability.acquire_import(source.spec.exports_root, 0) if operation == 'import'
            else availability.acquire_assigned(source))
    with pytest.raises(DataUnavailable, match='deferred to az-jamnps'):
        asyncio.run(call)
    request.assert_not_called()
    assert availability.store.storage_engine.as_dict() == before


@pytest.mark.parametrize('method,args', [
    ('authorize_submission', (bytes(32), 0, None, {})),
    ('complete_submission', (None, 146, [])),
    ('handle_request', (bytes(32), 137, [])),
])
def test_future_wire_entry_points_explicitly_reject_requests(source_data, method, args):
    availability, _, _, _ = local_runtime(source_data)
    with pytest.raises(NotImplementedError, match='deferred to az-jamnps'):
        asyncio.run(getattr(availability, method)(*args))


def test_refinement_waits_for_local_data_then_retries_successfully(runtime):
    exports = [b'x' * 4104]
    root = ConstantDepthMerkleTree(exports).root()
    runtime.app.working_state.recent_history.recent_blocks = [SimpleNamespace(reported=[
        SimpleNamespace(hash=b's' * 32, exports_root=root),
    ])]
    runtime.app.runtime = SimpleNamespace(availability=AvailabilityRuntime(runtime.app))
    item = submit(runtime, package(imports=[ImportSegment.from_segment_root(root, 0)]))

    async def run():
        worker = asyncio.create_task(runtime.pipeline._refine_worker())
        try:
            await runtime.pipeline._refine_queue.put(item)
            await asyncio.wait_for(runtime.pipeline._refine_queue.join(), timeout=2)
            assert item.status.Reportable
            assert runtime.invocations == runtime.signed == []
            runtime.app.d3l_store.store_import(root, 0, ImportedSegment(exports[0], ()))
            await runtime.pipeline._refine_queue.put(item)
            await asyncio.wait_for(runtime.pipeline._refine_queue.join(), timeout=2)
            assert item.status.Reported
            assert runtime.invocations[-1]['work_items_import_segments'] == [exports]
        finally:
            worker.cancel()
            with pytest.raises(asyncio.CancelledError):
                await worker

    asyncio.run(run())
