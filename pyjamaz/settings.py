import os

TEST_SUITE = 'tiny' # tiny, full or fuzz
GP_VERSION = '0.8.1'
APP_VERSION = '0.4.0'


def _apply_jam_fuzz_spec_override():
    global TEST_SUITE

    if os.getenv("JAM_FUZZ") is None:
        return

    jam_fuzz_spec = os.getenv("JAM_FUZZ_SPEC")
    if jam_fuzz_spec not in ("tiny", "full", "fuzz"):
        raise RuntimeError("JAM_FUZZ_SPEC must be set to 'tiny', 'full' or 'fuzz' when JAM_FUZZ is set")
    TEST_SUITE = jam_fuzz_spec


_apply_jam_fuzz_spec_override()

FUZZER_VERSION = 1
# Room for a maximum-size preimage extrinsic plus the rest of a full block.
FUZZER_MAX_MESSAGE_SIZE = 64 * 1024 * 1024
FUZZER_FEATURE_FORK = True
FUZZER_FEATURE_ANCESTRY = False
FUZZER_FEATURE_REFINE = True

DEBUG = False
PROFILING = False
SOLO_MODE = False
STORAGE_ENGINE = 'rocksdb' # memory | rocksdb | leveldb

# GP relaxation flags
SKIP_TIMESLOT_WALL_CLOCK_CHECK = False
SKIP_VALIDATE_GUARANTEES = False

DEBUG_PROGRAM_OVERRIDE = {}

USE_THREAD_POOL_SAFROLE = True
# Native VRF verification also uses threads; bound concurrent ticket jobs.
SAFROLE_THREAD_POOL_MAX_WORKERS = min(4, os.cpu_count() or 1)
USE_THREAD_POOL_ACCUMULATE = False
THREAD_POOL_MAX_WORKERS = os.cpu_count()

PVM_DEBUGGER = None         # Class handling all PVM (& hostcall) related logging
PVM_DEBUG = False
PVM_DEBUG_OPCODES = False
PVM_DEBUG_MEMORY = False

PVM_MIN_HEAP_SIZE = 0
PVM_MAX_HEAP_SIZE = 1_000_000*1000    #TODO: find out what it should be...

# Options: GRAYPAPER, CPYTHON, NUMBA_JIT, NUMBA_AOT
PVM_INTERPRETER = os.getenv("PVM_INTERPRETER", "NUMBA_AOT")

# A 32 MiB block preimage can occupy about 42.7 MiB when base64-encoded.
RPC_SERVER_MAX_SIZE = 48 * 1024 * 1024
RPC_CLIENT_MAX_SIZE = 48 * 1024 * 1024

GUARANTEE_SIGNATURE_WAIT_PERIOD = 2

try:
    from pyjamaz.local_settings import *
except ImportError:
    pass

_apply_jam_fuzz_spec_override()
