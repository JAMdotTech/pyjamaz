"""Chapter 14 local availability metadata, retention and verified import access.

JAMNP-S transport, peer acquisition and request serving are parked on az-jamnps.
Missing local data remains retryable while the networking entry points are stubs.
"""

import asyncio
import logging
from collections import deque

from jamcodec.base import JamBytes
from jamcodec.exceptions import ScaleDecodeException

from pyjamaz.availability import (
    DataUnavailable, ImportedSegment, import_reference, resolve_import_root, verify_import,
)
from pyjamaz.constants import WELL_KNOWN_STORAGE_KEYS
from pyjamaz.d3l import AvailabilitySource
from pyjamaz.erasure import erasure_data_shards
from pyjamaz.exceptions import ProcessWorkpackageError, StateTransitionError
from pyjamaz.graypaper_constants import (
    EPOCH_TIMESLOTS, ROTATION_PERIOD_CORE,
)
from pyjamaz.merkle import ConstantDepthMerkleTree
from pyjamaz.models.context import AppContext, BlockContext
from pyjamaz.models.state import AssurancesState, EntropyState, TimeslotState, ValidatorArchiveState, ValidatorPoolState
from pyjamaz.state.components import Assurances


class AvailabilityRuntime:
    BACKFILL_BATCH_SIZE = 64

    def __init__(self, app):
        self.app = app
        self._canonical_head = None
        self._canonical_hashes = set()
        self._canonical_cursor = None
        self._parents = {}
        # Discover ancestors backwards, then replay this queue oldest first.
        self._backfill_pending = deque()
        self._repair_blocks = {}
        self._backfill_wakeup = asyncio.Event()
        self._availability_finalized_hash = None
        self._availability_finalized_blocks = set()

    @property
    def store(self):
        if self.app.d3l_store is None:
            raise DataUnavailable('availability storage is disabled')
        return self.app.d3l_store

    def start(self, task_group):
        task_group.start_soon(self._backfill_worker)
        self._backfill_wakeup.set()

    def _head(self):
        storage = self.app.state_storage
        return getattr(storage, 'block_hash', None) or getattr(storage, 'finalized_block_hash', None)

    def _parent(self, block_hash):
        if block_hash not in self._parents:
            header = self.app.retrieve_block_header(block_hash)
            if header is not None:
                self._parents[block_hash] = header.parent
            else:
                parent = getattr(self.app.state_storage, 'parents', {}).get(block_hash)
                # A just-committed header may not yet have reached block storage.
                # Do not cache an absent parent: storage can become available later.
                if parent is not None:
                    self._parents[block_hash] = parent
                return parent
        return self._parents[block_hash]

    def _refresh_canonical_head(self):
        head = self._head()
        if head == self._canonical_head:
            return
        cursor, path = head, []
        while cursor is not None and cursor not in self._canonical_hashes and len(path) < self.BACKFILL_BATCH_SIZE:
            if cursor in path:
                cursor = None
                break
            path.append(cursor)
            cursor = self._parent(cursor)
        if cursor in self._canonical_hashes:
            old = self._canonical_head
            removed = 0
            while old is not None and old != cursor and removed < self.BACKFILL_BATCH_SIZE:
                self._canonical_hashes.discard(old)
                old = self._parents.get(old)
                removed += 1
            if old != cursor:
                # Do not walk an arbitrarily long discarded branch in one call.
                self._canonical_hashes.clear()
                self._canonical_cursor = cursor
                self._backfill_pending.clear()
            self._backfill_pending.extend(reversed(path))
        else:
            # A deep reorganization is discovered in bounded batches just like startup.
            self._canonical_hashes.clear()
            self._canonical_cursor = cursor
            self._backfill_pending.clear()
            self._backfill_pending.extend(reversed(path))
        self._canonical_head = head
        self._canonical_hashes.update(path)
        self._backfill_wakeup.set()

    def _lineage(self, head):
        """Use persisted headers; finalized state overlays need not retain ancestry."""
        seen = set()
        while head is not None and head not in seen:
            seen.add(head)
            head = self._parent(head)
        return seen

    def canonical(self, block_hash):
        self._refresh_canonical_head()
        return block_hash in self._canonical_hashes

    def source_for(self, **lookup):
        try:
            return self.store.source_for(**lookup, canonical=self.canonical)
        except DataUnavailable:
            self._backfill_sources()
            key = next(((kind, value) for kind, value in lookup.items() if value is not None), None)
            # Known registration/assurance blocks can repair a removed record at
            # the same head without rescanning every retained block.
            for block_hash in tuple(self._repair_blocks.get(key, ())):
                if self.canonical(block_hash):
                    self._backfill_block(block_hash)
            return self.store.source_for(**lookup, canonical=self.canonical)

    def _backfill_sources(self):
        """Discover and replay at most one small batch of retained historical context."""
        self._refresh_canonical_head()
        for _ in range(self.BACKFILL_BATCH_SIZE):
            cursor = self._canonical_cursor
            if cursor is None or cursor in self._canonical_hashes:
                self._canonical_cursor = None
                break
            self._canonical_hashes.add(cursor)
            self._backfill_pending.appendleft(cursor)
            self._canonical_cursor = self._parent(cursor)
        if self._canonical_cursor is not None:
            return
        for _ in range(self.BACKFILL_BATCH_SIZE):
            if not self._backfill_pending:
                break
            block_hash = self._backfill_pending.popleft()
            if self.canonical(block_hash):
                try:
                    self._backfill_block(block_hash)
                except OSError:
                    self._backfill_pending.appendleft(block_hash)
                    raise

    async def _backfill_worker(self):
        while True:
            await self._backfill_wakeup.wait()
            self._backfill_wakeup.clear()
            while True:
                try:
                    self._backfill_sources()
                except (OSError, DataUnavailable):
                    logging.exception('Historical availability backfill will retry later')
                    break
                if self._canonical_cursor is None and not self._backfill_pending:
                    break
                await asyncio.sleep(0)

    def _backfill_block(self, block_hash):
        block = self.app.retrieve_block_by_hash(block_hash)
        if block is None or not block.extrinsic.guarantees and not block.extrinsic.assurances:
            return
        # The accepted block identifies the records to retry if its historical
        # state is restored later. These hints do not establish source metadata.
        for guarantee in block.extrinsic.guarantees:
            self._remember_source_block(guarantee.report, block_hash)
        try:
            state = dict(self.app.state_storage.as_list_at(block.header.hash))
            def read(component, codec):
                return codec.from_jam_bytes(JamBytes(state[WELL_KNOWN_STORAGE_KEYS[component]]))
            pool = read(8, ValidatorPoolState)
            archive = read(9, ValidatorArchiveState)
            entropy = read(6, EntropyState)
            timeslot = TimeslotState(block.header.timeslot)
            context = BlockContext()
            context.set_guarantor_assignments(entropy, timeslot, pool)
            context.set_prev_guarantor_assignments(entropy, timeslot, pool, archive)
            self.record_committed(block, pool.validators, archive.validators, context,
                                  self._reported_from_block(block, pool))
        except (KeyError, ValueError, DataUnavailable, ScaleDecodeException, StateTransitionError):
            # Missing historical state must not be replaced with the current validator set.
            return

    def _reported_from_block(self, block, pool):
        if not block.extrinsic.assurances:
            return []
        try:
            # Reuse 10.14 and 11.17-18; disappearing assignments may also be
            # timeouts, disputes or resize, which must not be mistaken for assurance.
            parent_state = dict(self.app.state_storage.as_list_at(block.header.parent))
            prior_pool = ValidatorPoolState.from_jam_bytes(JamBytes(parent_state[WELL_KNOWN_STORAGE_KEYS[8]]))
            pending = AssurancesState.from_jam_bytes(JamBytes(parent_state[WELL_KNOWN_STORAGE_KEYS[10]]))
            rules = Assurances(BlockContext(), AppContext())
            intermediate = rules.state_transition_after_disputes(block.extrinsic.disputes, pending)
            return rules.state_transition_after_assurances(
                block.extrinsic.assurances, intermediate.intermediate_state_after_disputes,
                block.header, prior_pool, pool,
            ).reported
        except (KeyError, ValueError, DataUnavailable, ScaleDecodeException, StateTransitionError):
            return []  # Missing assurance context retains audit payloads conservatively.

    def record_committed(self, block, validators, archived_validators, context, available_reports):
        """Called after commit, while verified guarantee assignment identities are known."""
        if self.app.d3l_store is None:
            return
        self._parents[block.header.hash] = block.header.parent
        self._refresh_canonical_head()
        for guarantee in block.extrinsic.guarantees:
            self._remember_source_block(guarantee.report, block.header.hash)
            current = block.header.timeslot // ROTATION_PERIOD_CORE == guarantee.slot // ROTATION_PERIOD_CORE
            assignments = context.guarantor_assignments if current else context.prev_guarantor_assignments
            previous_epoch = ((block.header.timeslot - ROTATION_PERIOD_CORE) // EPOCH_TIMESLOTS
                              != block.header.timeslot // EPOCH_TIMESLOTS)
            guarantor_set = archived_validators if not current and previous_epoch else validators
            by_key = {v.ed25519: v for v in guarantor_set}
            guarantors = [by_key[assignments[s.validator_index].validator_ed25519]
                          for s in guarantee.signatures]
            source = AvailabilitySource(guarantee.report, list(validators), guarantors,
                                        block.header.hash, block.header.timeslot)
            try:
                source = self.store._source(source.identity)
            except DataUnavailable:
                pass  # The committed context can reconstruct a missing source record.
            self.store.register_source(source)
        for report in available_reports:
            self._remember_source_block(report, block.header.hash)
            try:
                self.store.mark_assured(report, block.header.hash, block.header.timeslot, self.canonical)
            except DataUnavailable:
                pass

    def _remember_source_block(self, report, block_hash):
        spec = report.package_spec
        for kind, value in (('package_hash', spec.hash), ('exports_root', spec.exports_root),
                            ('erasure_root', spec.erasure_root)):
            blocks = self._repair_blocks.setdefault((kind, value), deque(maxlen=self.BACKFILL_BATCH_SIZE))
            if block_hash not in blocks:
                blocks.append(block_hash)

    def refresh_sources(self):
        """Retry local metadata backfill; peer acquisition is deferred."""
        self._backfill_sources()

    def on_finalized(self, block_hash):
        # Only the application's explicitly confirmed finality path calls this hook.
        # Repeated or delayed confirmations must not move trusted availability finality backwards.
        if block_hash not in self._availability_finalized_blocks:
            self._availability_finalized_hash = block_hash
            self._availability_finalized_blocks = self._lineage(block_hash)
        block_hash = self._availability_finalized_hash
        header = self.app.retrieve_block_header(block_hash)
        if header is not None:
            self.store.prune(header.timeslot, self.canonical, self._availability_finalized_blocks.__contains__)

    def assigned_index(self, source):
        key = self.app.config.keys.ed25519.public_key
        for validator_index, validator in enumerate(source.validators):
            if validator.ed25519 == key:
                # JAMNP-S-e0b7d291:CE137: i=(c*D(v)+validator_index) mod v.
                return (source.report.core_index * erasure_data_shards(source.spec.erasure_shards)
                        + validator_index) % source.spec.erasure_shards
        raise DataUnavailable('this node was not an assurer of the source report')

    def assigned_ready(self, source):
        try:
            index = self.assigned_index(source)
            if self._assurance_finalized(source):
                self.store._row(source.spec, index)
            else:
                self.store.retrieve_validator_shard(source.spec, index)
            return True
        except DataUnavailable:
            return False

    def _assurance_finalized(self, source):
        return source.assured_block is not None and source.assured_block in self._availability_finalized_blocks

    async def acquire_assigned(self, source):
        """Expose retained assigned data; peer acquisition resumes on az-jamnps."""
        if not self.canonical(source.registered_block):
            raise DataUnavailable('source is no longer on the active branch')
        if not self.assigned_ready(source):
            raise DataUnavailable('assigned-shard networking is deferred to az-jamnps')

    async def acquire_package_imports(self, package, mappings):
        # GP-0.8.0-eq:14.15: BundleData restores manifest order and duplicates.
        needed = {(resolve_import_root(mappings, import_reference(entry)), entry.segment_index)
                  for item in package.items for entry in item.import_segments}
        for root, index in sorted(needed):
            await self.acquire_import(root, index)

    def _local_import(self, root, index):
        try:
            return self.store.retrieve_import(root, index)
        except DataUnavailable:
            stored = [bytes(segment) for segment in self.store.retrieve_segments(root).segments]
            tree = ConstantDepthMerkleTree(stored)
            if tree.root() != root:
                raise DataUnavailable('stored export segments do not match their root')
            if not 0 <= index < len(stored):
                raise ProcessWorkpackageError('import segment index out of range')
            imported = ImportedSegment(stored[index], tuple(tree.trace(index)))
            try:
                verify_import(root, index, imported)
            except ProcessWorkpackageError as exc:
                raise DataUnavailable('stored export segment is invalid') from exc
            return imported

    async def acquire_import(self, root, index):
        """Read verified local data; leave peer recovery for the networking branch."""
        try:
            return self._local_import(root, index)
        except DataUnavailable as exc:
            raise DataUnavailable('peer import acquisition is deferred to az-jamnps') from exc

    async def authorize_submission(self, peer_key, core_index, package, mappings):
        """Future JAMNP-S submission entry point; local RPC remains available."""
        raise NotImplementedError('JAMNP-S submissions are deferred to az-jamnps')

    async def complete_submission(self, context, kind, messages):
        """Future completion of a staged JAMNP-S submission."""
        raise NotImplementedError('JAMNP-S submissions are deferred to az-jamnps')

    async def handle_request(self, peer_key, kind, messages):
        """Future availability request/serve entry point."""
        raise NotImplementedError('JAMNP-S availability streams are deferred to az-jamnps')
