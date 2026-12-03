import asyncio
import json
import sys
import unittest
from os import path
from tempfile import TemporaryDirectory

from asyncclick.testing import CliRunner

from pyjamaz.app import Keys
from pyjamaz.cli import initialize_app, main
from pyjamaz.pvm.types import PVMProgram
from pyjamaz.settings import TEST_SUITE
from pyjamaz.signing import jam_ring_context


class TestCLI(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.runner = CliRunner()
        self.base_dir = path.join(path.dirname(path.abspath(__file__)), 'fixtures', 'cli')

    # TODO cover more CLI features
    async def test_generate_keys(self):

        result = await self.runner.invoke(main, [
            'keys', 'generate', '0x0000000000000000000000000000000000000000000000000000000000000000', '127.0.0.1', '9000'
        ])
        self.assertEqual(0, result.exit_code)

        output = json.loads(result.output)
        self.assertEqual('0x4418fb8c85bb3985394a8c2756d3643457ce614546202a2f50b093d762499ace', output['ed25519'])

    @unittest.skipUnless(TEST_SUITE == "tiny", "Bundled dev and docker chain specs use the tiny profile")
    async def test_bundled_chainspecs_initialize(self):
        for chainspec in ("dev", "docker"):
            with self.subTest(chainspec=chainspec), TemporaryDirectory() as directory:
                db_path = path.join(directory, "db")
                process = await asyncio.create_subprocess_exec(
                    sys.executable, "-m", "pyjamaz.cli", "init",
                    "--seed", "0x" + "00" * 32, "--chainspec", chainspec, "--db-path", db_path,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                )
                output, _ = await process.communicate()
                self.assertEqual(0, process.returncode, output.decode())

                app = await initialize_app(storage_engine="rocksdb", custom_db_path=db_path, pubsub=False)
                state = app.working_state
                self.assertEqual(state.recent_history.recent_blocks[-1].header_hash,
                                 app.state_storage.finalized_block_hash)
                expected_keys = [Keys.from_seed(i.to_bytes(4, "little") * 8)
                                 for i in range(len(state.validator_pool.validators))]
                self.assertEqual([v.bandersnatch for v in state.validator_pool.validators],
                                 [k.bandersnatch.public_key for k in expected_keys])
                self.assertEqual([v.ed25519 for v in state.validator_pool.validators],
                                 [k.ed25519.public_key for k in expected_keys])
                self.assertEqual(state.safrole.ring_commitment, jam_ring_context(
                    app.config.ring_data, [v.bandersnatch for v in state.safrole.validators],
                ).commitment)

                account = state.services.retrieve_service_account(0)
                self.assertEqual(account.code_hash.hex(),
                                 "518ae3b77c225658b674337577549b26e0f2fa960653690a95d67bfc26036f49")
                bootstrap = state.services.retrieve_preimage(0, account.code_hash)
                program = PVMProgram.from_serialized_bytes(bootstrap, b"", None)
                self.assertIsNotNone(program)
                self.assertTrue(program.code.is_valid(5))


if __name__ == '__main__':
    unittest.main()
