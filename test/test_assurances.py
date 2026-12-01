import json
import os
import unittest
from os import path
from typing import Optional

from pyjamaz.exceptions import StateTransitionError
from parameterized import parameterized

from pyjamaz.settings import TEST_SUITE
from pyjamaz.models.context import AppContext, BlockContext
from pyjamaz.state.components import Assurances
from pyjamaz.storage import InMemoryStorageEngine
from pyjamaz.models.block import Header, Assurance
from pyjamaz.models.common import ValidatorData
from pyjamaz.models.state import AssurancesState, ValidatorPoolState, TimeslotState
try:
    from test.vector_fixtures import stf_vector_dir
except ModuleNotFoundError:  # Direct script execution.
    from vector_fixtures import stf_vector_dir


VECTOR_DIR = stf_vector_dir("assurances", TEST_SUITE)


def get_test_vector_files(file_filter: Optional[str] = None):
    test_vectors = []

    abs_dir = VECTOR_DIR
    for filename in os.listdir(str(abs_dir)):
        if filename.endswith('.json'):
            if file_filter is None or file_filter in filename:
                test_vectors.append((f'{filename}', filename))
    return test_vectors


class TestAssurances(unittest.TestCase):

    def test_signature_binds_parent_without_serializing_it(self):
        from pyjamaz.graypaper_constants import CORE_COUNT
        from pyjamaz.runtime.extrinsics import BlockExtrinsicCollector
        from pyjamaz.signing import Ed25519Keypair

        parent = bytes(32)
        other_parent = b"\x01" * 32
        signer = Ed25519Keypair.from_seed(bytes(32))
        validator = ValidatorData(bytes(32), signer.public_key, bytes(144), bytes(128))
        bitfield = [True] * CORE_COUNT
        signature = signer.sign(Assurance.signing_payload(parent, bitfield))
        assurance = Assurance(bitfield, 1, signature)
        self.assertEqual(len(assurance.to_jam_bytes().to_bytes()), (CORE_COUNT + 7) // 8 + 2 + 64)
        self.assertTrue(Assurances.has_valid_signature(assurance, validator, parent))
        self.assertFalse(Assurances.has_valid_signature(assurance, validator, other_parent))

        collector = BlockExtrinsicCollector(bytes())
        collector.add_assurance(other_parent, Assurance(bitfield, 2, signature))
        collector.add_assurance(parent, assurance)
        collector.add_assurance(parent, Assurance(bitfield, 0, signature))
        collector.add_assurance(parent, assurance)
        self.assertEqual([a.validator_index for a in collector.collect_assurances(parent)], [0, 1])
        self.assertEqual(collector.collect_assurances(parent), [])

    @classmethod
    def setUpClass(cls):
        cls.storage_engine = InMemoryStorageEngine()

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
        header.parent = bytes.fromhex(test_vector["input"]["parent"][2:])

        extrinsic_assurances = [Assurance.from_json(a) for a in test_vector["input"]["assurances"]]
        pre_state_assurances = AssurancesState.from_json({"assurances": test_vector["pre_state"]["avail_assignments"]})
        pre_state_validator_pool = ValidatorPoolState.from_json(
            {"validators": test_vector["pre_state"]["curr_validators"]}
        )

        post_state_timeslot = TimeslotState(number=header.timeslot)

        # Prepare block context
        block_context = BlockContext()
        block_context.reset()
        app_context = AppContext()

        assurances = Assurances(block_context, app_context)
        try:

            assurances.validate_after_disputes(
                extrinsic_assurances=extrinsic_assurances,
                pre_state_validator_pool=pre_state_validator_pool,
                header=header,
            )

            intermediate_output = assurances.state_transition_after_assurances(
                extrinsic_assurances=extrinsic_assurances,
                intermediate_state_assurances_after_disputes=pre_state_assurances,
                header=header,
                pre_state_validator_pool=pre_state_validator_pool,
                # The official isolated component fixture uses a synthetic
                # three-validator posterior set in Tiny. Decode each record
                # without treating this fixture context as a canonical state.
                post_state_validator_pool=ValidatorPoolState(validators=[
                    ValidatorData.from_json(v)
                    for v in test_vector["pre_state"]["post_validators"]
                ]),
            )

            output = assurances.state_transition_after_guarantees(
                extrinsic_guarantees=[],
                intermediate_state_assurances_after_assurances=intermediate_output.intermediate_state_after_assurances,
                post_state_timeslot=post_state_timeslot,
                pre_state_validator_pool=pre_state_validator_pool
            )


            assurances_output = {'ok': {'reported': intermediate_output.to_json()['reported']}}
            post_state = output.post_state.to_json()
        except StateTransitionError as e:
            assurances_output = {'err': e.custom_error_code.name}
            post_state = {
                "assurances": test_vector['pre_state']['avail_assignments'],
            }

        self.assertDictEqual(test_vector['output'], assurances_output)

        self.assertListEqual(
            test_vector['post_state']['avail_assignments'], post_state['assurances'], f'{name} fails'
        )


if __name__ == '__main__':
    unittest.main()
