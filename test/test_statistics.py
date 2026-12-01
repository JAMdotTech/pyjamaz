import json
import os
import unittest
from typing import Optional

from jamcodec.types import VarInt64
from parameterized import parameterized

from pyjamaz.settings import TEST_SUITE
from pyjamaz.graypaper_constants import CORE_COUNT
from pyjamaz.models.context import AppContext, BlockContext
from pyjamaz.state.components import Statistics
from pyjamaz.storage import InMemoryStorageEngine
from pyjamaz.models.block import Header, Extrinsic
from pyjamaz.models.state import ActivityRecord, StatisticsState, TimeslotState, ValidatorPoolState
try:
    from test.vector_fixtures import stf_vector_dir
except ModuleNotFoundError:  # Direct script execution.
    from vector_fixtures import stf_vector_dir


VECTOR_DIR = stf_vector_dir("statistics", TEST_SUITE)


def get_test_vector_files(file_filter: Optional[str] = None):
    test_vectors = []

    abs_dir = VECTOR_DIR
    for filename in os.listdir(str(abs_dir)):
        if filename.endswith('.json'):
            if file_filter is None or file_filter in filename:
                test_vectors.append((f'{filename}', filename))
    return test_vectors


class TestStatistics(unittest.TestCase):

    def test_validator_activity_uses_compact_naturals(self):
        counters = (0, 127, 128, 2**32 + 1, 2**32 - 1, 1)
        record = ActivityRecord(*counters)
        encoded = record.to_jam_bytes()
        self.assertEqual(encoded.to_bytes(), b"".join(VarInt64.encode(value).to_bytes() for value in counters))
        self.assertEqual(ActivityRecord.from_jam_bytes(encoded), record)

    @classmethod
    def setUpClass(cls):
        cls.block_context = BlockContext()
        cls.app_context = AppContext()

    @staticmethod
    def load_test_vector_data(test_vector_file):
        test_vector_file = VECTOR_DIR / test_vector_file
        with open(test_vector_file) as f:
            return json.load(f)

    @parameterized.expand(get_test_vector_files(file_filter=''))
    def test_vector(self, name, test_file):

        test_vector = self.load_test_vector_data(test_file)

        header = Header.default()

        header.timeslot = test_vector["input"]["slot"]
        header.author_index = test_vector["input"]["author_index"]

        extrinsic = Extrinsic.from_json(test_vector["input"]["extrinsic"])

        pre_state_statistics = StatisticsState.from_json({
            "vals_current": test_vector["pre_state"]["vals_curr_stats"],
            "vals_last": test_vector["pre_state"]["vals_last_stats"],
            "cores": [
                {
                    "da_load": 0,
                    "popularity": 0,
                    "imports": 0,
                    "exports": 0,
                    "extrinsic_size": 0,
                    "extrinsic_count": 0,
                    "bundle_size": 0,
                    "gas_used": 0
                }
                for _ in range(CORE_COUNT)
            ],
            "services": [],
        })

        pre_state_timeslot = TimeslotState(number=test_vector["pre_state"]["slot"])
        post_state_timeslot = TimeslotState(number=test_vector["post_state"]["slot"])
        post_state_validator_pool = ValidatorPoolState.from_json({"validators": test_vector["post_state"]["curr_validators"]})

        statistics = Statistics(self.block_context, self.app_context)

        self.block_context.reporters = []
        self.block_context.accumulation_statistics = {}

        for guarantee in extrinsic.guarantees:
            for signature in guarantee.signatures:
                self.block_context.reporters.append(
                    post_state_validator_pool.validators[signature.validator_index].ed25519
                )

        output = statistics.state_transition(
            extrinsic_guarantees=extrinsic.guarantees,
            extrinsic_preimages=extrinsic.preimages,
            extrinsic_assurances=extrinsic.assurances,
            extrinsic_tickets=extrinsic.tickets,
            pre_state_timeslot=pre_state_timeslot,
            post_state_timeslot=post_state_timeslot,
            post_state_validator_pool=post_state_validator_pool,
            pre_state_statistics=pre_state_statistics,
            header=header
        )

        output_json =output.post_state.to_json()

        self.assertEqual(
            test_vector['post_state']['vals_curr_stats'], output_json['vals_current'], f'vals_current fails'
        )
        self.assertEqual(
            test_vector['post_state']['vals_last_stats'], output_json['vals_last'], f'vals_last fails'
        )


if __name__ == '__main__':
    unittest.main()
