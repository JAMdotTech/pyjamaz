import asyncio
import json
import os
import unittest
from types import SimpleNamespace
from typing import Optional

from pyjamaz.exceptions import StateTransitionError
from parameterized import parameterized
from jamcodec.base import JamBytes
from jamcodec.types import Struct, VarInt64, Vec

from pyjamaz.graypaper_constants import MAXIMUM_EXTRINSIC_PREIMAGES, MAXIMUM_EXTRINSIC_PREIMAGE_BYTES
from pyjamaz.hashing import blake2b_256_hash
from pyjamaz.models.context import AppContext, BlockContext
from pyjamaz.models.stf_output import ServicesErrorCode
from pyjamaz.runtime.extrinsics import BlockExtrinsicCollector
from pyjamaz.state.storage import StateStorage
from pyjamaz.state.components import Services
from pyjamaz.storage import InMemoryStorageEngine
from pyjamaz.models.block import Block, Extrinsic, Header, Preimage
from pyjamaz.models.state import TimeslotState, ServicesState, ServiceAccount, PendingChanges
from pyjamaz.settings import TEST_SUITE
try:
    from test.vector_fixtures import stf_vector_dir
except ModuleNotFoundError:  # Direct script execution.
    from vector_fixtures import stf_vector_dir


VECTOR_DIR = stf_vector_dir("preimages", TEST_SUITE, local_profiled=False)


def get_test_vector_files(file_filter: Optional[str] = None):
    test_vectors = []

    abs_dir = VECTOR_DIR
    for filename in os.listdir(str(abs_dir)):
        if filename.endswith('.json'):
            if file_filter is None or file_filter in filename:
                test_vectors.append((f'{filename}', filename))
    return test_vectors


class TestPreimages(unittest.IsolatedAsyncioTestCase):


    def setUp(self):
        storage_engine = InMemoryStorageEngine()
        self.block_context = BlockContext()

        self.app_context = AppContext(state_storage=StateStorage(storage_engine))

    def test_preimage_entry_limit_and_producer_overflow(self):
        pending = [Preimage(requester, bytes()) for requester in range(MAXIMUM_EXTRINSIC_PREIMAGES + 1)]
        collector = BlockExtrinsicCollector(bytes())
        collector.preimage_queue = [*reversed(pending), pending[0]]
        service_state = SimpleNamespace(is_preimage_needed=lambda _: True)

        self.assertEqual(collector.collect_preimages(service_state), pending[:-1])
        self.assertEqual(collector.collect_preimages(service_state), pending[-1:])

        with self.assertRaises(StateTransitionError) as error:
            Services(self.block_context, self.app_context).validate_extrinsic_preimages(pending, service_state)
        self.assertEqual(error.exception.custom_error_code, ServicesErrorCode.preimages_too_big)

        count = VarInt64.encode(len(pending)).to_bytes()
        with self.assertRaisesRegex(ValueError, "invalid sequence length"):
            Extrinsic.from_jam_bytes(JamBytes(b"\x00" + count))

    async def test_payload_limit_and_block_message_boundary(self):
        from pyjamaz.fuzzer.v1.types import FuzzerMessage

        service_state = SimpleNamespace(is_preimage_needed=lambda _: True)
        max_payload = Preimage(0, bytes(MAXIMUM_EXTRINSIC_PREIMAGE_BYTES))
        overflow = Preimage(1, b"\x01")
        collector = BlockExtrinsicCollector(bytes())
        collector.preimage_queue = [max_payload, overflow]
        preimages = collector.collect_preimages(service_state)
        self.assertEqual(preimages, [max_payload])
        self.assertEqual(collector.collect_preimages(service_state), [overflow])

        services = Services(self.block_context, self.app_context)
        services.validate_extrinsic_preimages(preimages, service_state)
        extrinsic = Extrinsic.default()
        extrinsic.preimages = preimages
        block = Block(Header.default(), extrinsic)
        message = FuzzerMessage(import_block=block).fuzzer_encode()
        self.assertEqual(int.from_bytes(message[:4], "little"), len(message) - 4)
        reader = asyncio.StreamReader()
        reader.feed_data(message)
        del message
        decoded = await FuzzerMessage.fuzzer_decode(reader)
        self.assertEqual(decoded.import_block.extrinsic.preimages, preimages)

        extrinsic.preimages = [max_payload, overflow]
        with self.assertRaises(StateTransitionError) as error:
            services.validate_extrinsic_preimages(extrinsic.preimages, service_state)
        self.assertEqual(error.exception.custom_error_code, ServicesErrorCode.preimages_too_big)
        with self.assertRaisesRegex(ValueError, "preimages extrinsic exceeds its size limits"):
            block.to_jam_bytes()

        fields = Extrinsic.to_codec_def().arguments | {'preimages': Vec(Preimage.to_codec_def())}
        invalid = block.header.to_jam_bytes() + Struct(**fields).encode(extrinsic.serialize())
        with self.assertRaisesRegex(ValueError, "preimages extrinsic exceeds its size limits"):
            Block.from_jam_bytes(invalid)

    @staticmethod
    def load_test_vector_data(test_vector_file):
        test_vector_file = VECTOR_DIR / test_vector_file
        with open(test_vector_file) as f:
            return json.load(f)

    @parameterized.expand(get_test_vector_files(file_filter=''))
    async def test_vector(self, name, test_file):

        test_vector = self.load_test_vector_data(test_file)

        header = Header.default()

        header.timeslot = test_vector["input"]["slot"]

        # Set up pre-state
        post_state_timeslot = TimeslotState(number=header.timeslot)

        extrinsic_preimages = [Preimage.from_json(p) for p in test_vector["input"]["preimages"]]

        # Prepare block context
        self.block_context.reset()

        services = Services(self.block_context, self.app_context)

        pre_services = ServicesState(
            services={}
        )

        pre_services.set_state_storage(self.app_context.state_storage)
        pre_services.pending_changes = PendingChanges()

        # Store services and preimages in storage engine
        for s in test_vector["pre_state"]["accounts"]:
            service_account = ServiceAccount(
                code_hash=bytes(32),
                balance=s["id"],
                gas_limit_accumulate=0,
                gas_limit_on_transfer=0,
                footprint_storage_items=0,
                footprint_storage_bytes=0,
                storage_items={},
                preimages={},
                preimage_availability={},
                deposit_offset=0,
                creation_slot=0,
                last_accumulation_slot=0,
                parent_service=0
            )
            pre_services.store_service_account(s["id"], service_account)
            pre_services.retrieve_service_account(s["id"])

            for preimage in s["data"]["preimage_blobs"]:
                pre_services.store_preimage(
                    service_account_id=s["id"], preimage_blob=bytes.fromhex(preimage["blob"][2:])
                )
                pre_services.retrieve_preimage(s["id"], blake2b_256_hash(bytes.fromhex(preimage["blob"][2:])))

            for preimage in s["data"]["preimage_requests"]:
                pre_services.store_preimage_availability(
                    service_account_id=s["id"],
                    preimage_hash=bytes.fromhex(preimage["key"]["hash"][2:]),
                    preimage_length=preimage["key"]["length"],
                    value=preimage["value"]
                )
                pre_services.retrieve_preimage_availability(s["id"], bytes.fromhex(preimage["key"]["hash"][2:]), preimage["key"]["length"])

        try:

            services.validate_extrinsic_preimages(
                extrinsic_preimages=extrinsic_preimages,
                pre_state_services=pre_services,
            )

            output = await services.state_transition_after_preimages(
                extrinsic_preimages=extrinsic_preimages,
                intermediate_state_after_accumulation=pre_services,
                post_state_timeslot=post_state_timeslot,

            )

            services_output = {
                'ok': None
            }

            output.post_state.add_pending_changes()

            # Transform post_state to test format
            post_state = {
                'accounts': [
                    {
                        "id": s[0],
                        "data": {
                            "preimage_blobs": [
                                {
                                    "hash": p[0],
                                    "blob": p[1]
                                } for p in sorted(s[1]["preimages"], key=lambda item: item[0])
                            ],
                            "preimage_requests": [
                                {
                                    "key": {
                                        "hash": h[0][0],
                                        "length": h[0][1]
                                    },
                                    "value": h[1]
                                } for h in s[1]["preimage_availability"]],
                        }
                    } for s in output.post_state.to_json()["services"]
                ]
            }

        except StateTransitionError as e:
            services_output = {'err': e.custom_error_code.name}
            post_state = {
                "accounts": test_vector['pre_state']['accounts'],
            }

        self.assertDictEqual(test_vector['output'], services_output)

        self.assertListEqual(
            test_vector['post_state']['accounts'], post_state['accounts'], f'{name} fails'
        )


if __name__ == '__main__':
    unittest.main()
