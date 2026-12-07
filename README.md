# pyJAMaz
A Python implementation of the [JAM protocol](https://graypaper.com/).

This branch targets Graypaper 0.8.1. Start it from a matching genesis or
checkpoint in a fresh database. The default database directory is `db-gp0.8.1`.
Use `v0.3.10-gp0.8.0` to replay GP 0.8.0 chains and traces.
See the [GP 0.8.1 implementation report](docs/gp-0.8.1-upgrade.md).

## Install from source

```bash
pip install .
```

## Run fuzzer target
```bash
JAM_FUZZ=1 JAM_FUZZ_SPEC=fuzz pyjamaz fuzzer target --socket-path=/tmp/jam_target.sock
```

The upstream GP 0.8.1 fuzzer examples use the `fuzz` profile with 17 cores and
51 genesis validators. Use a matching checkpoint and select `--spec fuzz` in
minifuzz. [Fuzz protocol parameters](https://github.com/jam-conformance/jam-fuzzing/pull/237)

The v1 target skips the historical lookup-anchor check (GP 11.38) only during
imports in sessions where the peers did not both advertise ancestry support,
as required by the conformance protocol. Lookup age and recent-anchor checks
remain active. Ordinary block imports retain strict ancestry validation.
Ancestry support remains unadvertised: v1 hash/slot hints alone do
not supply the historical state-root commitments required by GP 0.8.1.

`traces <folder>` and `fuzzer traces <folder>` accept shortened conformance traces
without `genesis.bin`. Both use the first record's header and posterior state as
the initialization checkpoint, then replay the remaining candidates. The fuzzer
client opens a fresh session for each independent trace directory and verifies
the target's actual parent state after an expected rejection.
For local `traces` replay, the CLI reports the fuzzer ancestry policy when loading
the checkpoint; use `--strict-ancestry` to retain the historical lookup check.
Local corpora with `genesis.bin` always retain strict ancestry validation.
For `fuzzer traces`, the handshake determines the ancestry policy.

## Running fuzzer target using Docker

```bash
docker run -v /tmp:/tmp \
           -e JAM_FUZZ=1 \
           -e JAM_FUZZ_SPEC=fuzz \
           -e JAM_FUZZ_DATA_PATH=/tmp/pyjamaz_data/ \
           -e JAM_FUZZ_SOCK_PATH=/tmp/jam_target.sock \
           -e JAM_FUZZ_LOG_LEVEL=info \
           jamdottech/pyjamaz:latest
```

## Build and publish multi-arch Docker image
```bash
docker buildx create --name multiarch-builder --use
docker buildx inspect --bootstrap
docker buildx build --platform linux/amd64,linux/arm64 -t jamdottech/pyjamaz -t jamdottech/pyjamaz:vX.Y.Z-gpX.Y.Z --push .
```

The Docker build warms the Numba cache from the interpreter's canonical
signatures and stops on compilation errors. After removing Python sources, it
runs `scripts/check_numba_cache.py` in a fresh process with project recompilation
blocked by the cache-only guard. The check executes a small PVM program and verifies
its registers, gas, program counter, exit status, and interpreter cache hit.
Both target architectures must pass this check before an image is published.

## JAM prize M1 accounts
* Polkadot: 146CmUoArEi1E2AogKCU5gkhBSN6BLDzxecFSCDAgVyEshra
* Kusama: DBPAKp9B2gpBr9YmvqXyewYkR4ZwTn9uJDt64zGcVjZeiGi

## Fellowship M1 nominations
* Fellowship Rank III nomination: [Arjan Zijderveld](https://github.com/arjanz)
* Fellowship Rank II nomination: [Emiel Sebastiaan](https://github.com/emielsebastiaan)

## License
https://github.com/JAMdotTech/pyjamaz/blob/main/LICENSE

## Graypaper 0.8.1 PVM tests

The default instruction suite uses `test/fixtures/pvm/programs`.

Run from the repository root with the project dependencies installed:

```bash
python -m pytest test/test_pvm_instructions.py -q
python -m pytest test/test_pvm_code_limits.py test/test_pvm_memory.py test/test_hostcalls_general.py test/test_hostcalls_accumulate.py -q
```

Set `PVM_INTERPRETER` to `GRAYPAPER`, `CPYTHON`, `NUMBA_JIT`, or `NUMBA_AOT`
(the default) to select a backend. Rebuild precompiled Numba caches when deploying
this change; `NUMBA_CACHE_DIR` can select an empty directory for verification.

The PVM uses the GP 0.8.1 host-call ABI, including `compile` and `supervisor`,
and the gas schedule in Appendix I.4.5. Rebuild guest programs that use the
earlier host-call numbering or argument layouts. The interpreter exposes the
stopping instruction for diagnostics. Terminal VM results reset the program
counter and gas-paid flag as specified in Appendix A.1.
