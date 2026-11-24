# Chapter 14 and Appendix H: Implementation Analysis

Date: 2026-11-09

Last updated: 2026-11-11

Repository: `/Users/arjan/Development/pyjamaz`

Specification: [Graypaper 0.8.0, June 3, 2026](</Users/arjan/Documents/Jamdot Tech/Graypaper/graypaper-0.8.0.pdf>), Chapter 14 (pages 26–29) and Appendix H (pages 71–73).

The JAMNP-S v1 prototype and its peer/QUIC tests are parked on the local branch `az-jamnps`. The current feature branch keeps the local Chapter 14 calculations, canonical RPC submission, verified import storage, metadata and retention services. Peer acquisition and wire submission/serving are explicit stubs; absent local data raises retryable `DataUnavailable`. The pre-feature block transport, CLI and certificate behavior are restored to `750c1f16`.

The three later local fixes remain reverted as requested. Consequently, the explicit finality guard can still mistake an allocated candidate for committed state, older local reports lack provenance-index migration, and missing historical headers/bodies can be dropped from backfill progress. Those issues remain deferred in the saved local patch and are not solved by parking networking.

Specification precedence is the [v0.8.0 release](https://github.com/jam-conformance/jam-test-vectors/releases/tag/v0.8.0) at `d3c089c9a1d5352ad353626d7a2db8589f137b2a`, the explicitly selected additional [PR #563](https://github.com/gavofyork/graypaper/pull/563) exception, then GP 0.8.0. The parked networking branch targets [JAMNP-S v1 at e0b7d291](https://github.com/zdave-parity/jam-np/blob/e0b7d2910afc0a7406043a4c79828edbcc357c2e/simple.md).

## Changes on this branch and their motivation

Branch: `az-segment-recovery-import`. The first branch change below follows `750c1f16`.

| Commit | Change | Motivation |
|---|---|---|
| `4d6e4725` | Complete Appendix H recovery, proof-page decoding, verified individual-import storage and local refinement imports | Recover using the source report's dimensions and deliver verified segments to real PVM `fetch` selectors 5/6. |
| `0e780285` | Checkpoint pending Chapter 14 submission, authorization, artifact/proof, source-storage, runtime and networking work, together with existing source utilities, documentation and regression fixtures | Preserve the state before the local review fixes. This commit includes pre-existing pending work; it does not imply that every included utility/test was newly implemented for Chapter 14. Generated databases, environments, logs and local artifacts were left untouched. |
| `f19d3118` | Isolate missing/corrupt source records and index successful local reports by export root | Keep healthy sources available and protect shared retained data when metadata is incomplete. Let import eligibility recognize locally computed sources after restart. |
| `fb90f1b2` | Check all import roots before runtime refinement | A valid Merkle proof establishes segment membership, while source provenance must also be known. Recent reports, successful local reports and canonical source records supply that provenance. Unknown roots remain retryable. |
| `5a61dee0` | Correct tagged-import equation comments from C.35 to C.37 | Make the code references match the pinned GP. Encoding behavior is unchanged. |
| `04a9af52` | Bind replayed assurances to the matching report and an existing registration at the assurance slot | Prevent historical replay from attaching an old assurance to a later registration or another report sharing an erasure root. Preserve existing canonical assurance references. |
| `2309d233` | Fall back to the finalized head after restart; bound metadata backfill; normalize corrupt local export caches | Keep retained sources available after startup, avoid full-history rescans per miss/head, repair missing records from retained context, and keep local cache failures retryable. |
| `c64a886f` | Require explicit trusted finality before availability pruning | Existing parent-finalization conventions must not authorize deletion. Confirmations can lag storage finality without rewinding storage; repeated/older confirmations cannot regress trusted availability finality. |

For review, use `git diff 0e780285..HEAD` for the incremental local fixes and `git diff 750c1f16..HEAD` for the complete branch. `git show <commit>` isolates each change. The networking-parking change restores the pre-feature transport and CLI, removes the added availability wire codecs and peer workers, and preserves their implementation/tests on `az-jamnps`. The parking branch has a restoration commit above the stubbed feature branch, so the deferred implementation can be reviewed and brought back later.

The GP-facing signatures and return values remain unchanged:

```python
compute_work_report(package, core_index, mappings, erasure_shards)  # Xi(p,c,l,v), 14.13
assemble_bundle(package, mappings)                                # B(p,l), 14.16
availability_spec(package_hash, bundle, exports, validator_count) # A(h,b,s,v), 14.18
```

The runtime checks source provenance before `Psi_R`, including for a fully supplied bundle or an individually cached import. A cached segment or complete export set alone does not establish a known source. The 672-epoch retention minimum is not imposed as an additional consensus-validity cutoff on otherwise known, available imports.

Historical discovery and replay process bounded batches of 64 blocks and yield between background batches. Parent/canonical caches avoid repeating full ancestry walks. Missing historical state remains unavailable; restoring retained context permits targeted repair without inventing the original validator set.

Storage finalization retains availability data by default. A future trusted-finality integration can explicitly call:

```python
await app.finalize(header_hash, availability_finality_confirmed=True)
```

The confirmation checks retained active ancestry, but its use of `has_state_at` is not sufficient evidence that a candidate overlay was committed; that known guard issue remains deferred. An older canonical checkpoint can confirm availability without moving storage finality backwards. Trusted availability-finality knowledge is deliberately conservative after restart: it must be confirmed again before pruning. Until that integration supplies confirmations, audit payloads are retained. The existing 672-epoch minimum, shared-data protection and active-request protection still apply when pruning is authorized.

Remaining networking review work includes historical/current/builder access rules, CE133 import acquisition, missing-ancestor catch-up, response limits during reading, persistent-link key pinning and checkpoint/genesis configuration. Full guarantee coordination, assurance voting and audit/judgment production also remain outside these local fixes. Existing automatic assurance production is not newly gated by this change.

## Assessment

**Appendix H recovery and the local Chapter 14 submission, report, artifact and import path are implemented, including the five local review fixes and conservative retention guard. Networking is stubbed here, with the prototype and its deferred review findings preserved on `az-jamnps`. Full guarantee coordination, assurance voting and audit judgments remain Chapters 15–17 work. The selected PR #563 equality and footprint policies are retained.**

The analysis compared the specification with the relevant code, reran tests and reproduced several boundary cases.

“Implemented” below means the calculation or behavior exists in executable code. It does not automatically mean the corresponding distributed node workflow is complete.

## Chapter 14: Equation-by-equation status

Chapter 14 defines deterministic calculations and data services used by later validator roles. The GP-facing interfaces retain their original arguments and return values; convenience functions compose those calculations.

| GP reference | Requirement | Current implementation |
|---|---|---|
| **14.1** | Segments contain exactly 4,104 bytes | **Implemented.** Import verification enforces this size; export host calls pad segments to it. |
| **14.2–14.3** | Work-package and work-item structures, including manifests and tagged import references | **Implemented.** Models, codecs and the distinction between segment roots and tagged package hashes exist. Package validation enforces 1–16 items. |
| **14.4** | At most eight dependencies | **Implemented.** Counts unique tagged package references plus context prerequisites, following the equation. |
| **14.5** | Package-wide export, import and extrinsic limits | **Implemented.** Limits are 3,072 exports, 3,072 imports and 128 extrinsics. |
| **14.6–14.8** | Package footprint and import-proof allowance | **Implemented.** Includes authorization/configuration bytes, payloads, imported segments and declared extrinsic lengths. `W_F = 4,488`; the package footprint limit is 13,791,360 bytes. |
| **14.9** | Aggregate refinement and accumulation gas budgets | **Different from the printed equation.** The PDF uses `<`; the implementation permits equality. |
| **14.10** | Convert each work item into its digest | **Implemented.** Copies identifiers, gas allowance, result and manifest counters, and hashes the payload. |
| **14.11** | Authorizer identity and historical authorization-code lookup | **Implemented.** Authorizer hash uses the authorization-code hash and configuration. Code lookup checks historical availability at the lookup-anchor slot. |
| **14.12** | Construct paged proofs for exported segments | **Implemented.** Encoding, decoding, canonical-count checks, padding validation and direct-proof reconstruction exist. |
| **14.13** | Compute `Ξ(p,c,l,v)` | **Implemented.** Authorization precedes bundle validation/acquisition. Runtime and public `Ξ` share the authorized report calculation, with one authorization per unchanged attempt. |
| **14.14** | Package-hash-to-export-root correspondence | **Implemented.** Recent/pending report mappings and canonical source records establish correspondence. Builder mappings are checked against known reports. Local artifacts remain distinct from chain-backed sources. |
| **14.15** | `X`, `L_l`, `S_l` and `J_l` | **Implemented locally.** Known-source checks precede supplied/cached imports; imports are verified before use. Peer requests and recovery are deferred to `az-jamnps`; the feature branch uses local data and explicit acquisition stubs. |
| **14.16** | Assemble the auditable bundle `B(p,l)` | **Implemented.** A shared canonical codec covers production RPC, client and fuzzer submission, including import justifications. Truncation, conflicting data, noncanonical encoding and trailing data are rejected. |
| **14.17** | Derive the package availability specification from the computed bundle and exports | **Implemented.** Report construction calls `A` with the package hash, assembled bundle, flattened exports and explicit assurer count. |
| **14.18** | Calculate availability commitments | **Implemented.** `availability_spec` returns only the GP specification; `build_availability_artifacts` shares its calculation and retains encoded rows and proofs for distribution. |
| **14.19** | Zero padding | **Implemented.** Encoding pads to the required alignment; blob recovery verifies discarded padding is zero. |

The main implementation locations are [package validation, imports and availability calculations](/Users/arjan/Development/pyjamaz/pyjamaz/availability.py:25), [report computation](/Users/arjan/Development/pyjamaz/pyjamaz/refinement.py:25), and [digest construction](/Users/arjan/Development/pyjamaz/pyjamaz/models/common.py:513).

Some TODO comments in the package models are outdated: the corresponding limits are now enforced by `validate_work_package`. Those comments should not be interpreted as evidence that the limits are absent.

### Gas-limit compatibility policy

The gas boundary is a deliberate compatibility policy, rather than an unimplemented check. On page 27, equation 14.9 requires:

```text
sum(accumulation budgets) < G_A
sum(refinement budgets)   < G_R
```

The code rejects only values *greater than* the limit, therefore permitting equality. Its comments and documentation explicitly attribute this to PR #563. Acceptance was reproduced with both declared budgets exactly at their limits. See the [validation check](/Users/arjan/Development/pyjamaz/pyjamaz/availability.py:49) and [documented policy](/Users/arjan/Development/pyjamaz/docs/stfs/rho.md:34).

This is the selected additional exception to the release/GP source policy. No alternative strict-14.9 mode is introduced.

### Authorization ordering

Cheap package/core checks precede Is-Authorized, which runs against a detached service-state snapshot. Bundle hashing, import-proof validation and peer recovery follow successful authorization. The parked CE133/146 implementation uses a bounded initial QUIC receive window and expands it after authorization. On this branch those wire entry points raise `NotImplementedError`; canonical local RPC submission remains available.

The runtime binds that result to the package, requested core, committed head/root and ordered validator keys. It reuses the result through the private authorized-report calculation and restarts when those inputs become stale. Public `Ξ(p,c,l,v)` retains its signature and report-only return value. See [report computation](/Users/arjan/Development/pyjamaz/pyjamaz/refinement.py) and [runtime orchestration](/Users/arjan/Development/pyjamaz/pyjamaz/runtime/pipelines/refine.py).

### Result and export behavior

The result and export behavior is implemented carefully. Equation 14.13’s precedence is reflected in the code:

- Oversized output becomes `digest_oversize`.
- An incorrect export count becomes `bad_exports`.
- Failed items contribute exactly their declared number of zero segments.
- Later items receive export offsets that include those declared positions.
- Successful output sizes accumulate together with the authorization trace.

This preserves the meaning of subsequent segment indexes even when an earlier item fails. These cases are covered by the migrated export-padding tests.

### Local imports into the real refine PVM

Imported segments now reach the real refine PVM. The local path supports:

- Direct segment-root references and tagged work-package references.
- Direct import proofs or reconstructed proof pages.
- Recovery using the source report’s assurer count.
- Persistent storage of individually verified imports.
- Fallback to complete stored export sets.
- Multiple work items, duplicate imports and manifest ordering.
- `fetch` selector 5 for another item’s imports and selector 6 for the current item’s imports.

The runtime retries when local data is missing or corrupt. Recovered imports and complete stored exports produce identical bundle and report bytes in integration tests. See [runtime acquisition](/Users/arjan/Development/pyjamaz/pyjamaz/runtime/pipelines/refine.py:125) and [verified import storage](/Users/arjan/Development/pyjamaz/pyjamaz/d3l.py:51).

### Production bundle RPC ingestion

The RPC preserves `[core_index, encoded_bundle]` and queues the complete canonical bundle. The client accepts import segments and required justifications; import-free calls remain compatible. The queued core is honored, and execution validates the supplied bundle after authorization. The same codec is used by the fuzzer adapter. See [bundle codec](/Users/arjan/Development/pyjamaz/pyjamaz/bundle.py), [RPC](/Users/arjan/Development/pyjamaz/pyjamaz/rpc/rpc.py) and [client](/Users/arjan/Development/pyjamaz/pyjamaz/rpc/ws_client.py).

## Appendix H: Mathematical implementation

Appendix H is implemented through a small Python interface backed by the native erasure library. The absence of separate Python functions for every mathematical definition is not a missing feature: splitting, joining, transposition and field operations are implemented within the encoding/recovery path.

| GP reference | Definition | Assessment |
|---|---|---|
| **H.1** | Compute `D(v)` | **Implemented.** Selects the largest permitted divisor that allows segments to encode without padding. |
| **H.2** | Split a byte sequence | **Implemented within the native layout and Python slicing operations.** No separate public function is necessary. |
| **H.3** | Join subsequences | **Implemented.** Includes the systematic recovery fast path. |
| **H.4** | Transposition | **Implemented.** Native encoding/recovery operates on the required two-byte columns; availability construction also transposes segment data into validator rows. |
| **H.5** | `Cᵛₖ(d)` chunk encoding | **Implemented as `encode_chunks`.** Validates dimensions and returns `v` chunks of `2k` bytes. |
| **H.6** | `Rᵛₖ(c)` indexed recovery | **Implemented as `recover_chunks`.** Requires exactly `D(v)` indexed chunks, uses ordered concatenation for systematic chunks, otherwise invokes native recovery. |
| **H.7–H.8** | Field polynomial and GF(2¹⁶) construction | **Implemented through the native dependency.** The inspected backend uses `0x1002D`, matching the PDF’s polynomial. |
| **H.9–H.10** | Word representation, Cantor basis and validator-index representation | **Implemented through the native dependency.** All 16 basis values were compared with the PDF and matched. |
| **H.11–H.12** | Interpolation and evaluation of the generator polynomial | **Implemented through the native dependency.** Encoding and recovery are exercised against pinned external vectors. |

The Python interfaces and equation mappings are in [erasure.py](/Users/arjan/Development/pyjamaz/pyjamaz/erasure.py:8). The native adapter’s per-column encoding and recovery are visible in [the binding implementation](/Users/arjan/Development/py-jam-erasure-bindings/rust/src/lib.rs:100).

The resulting dimensions also match the parameterized specification:

| Assurers `v` | Original chunks `D(v)` | Bytes per chunk for one 4,104-byte segment |
|---:|---:|---:|
| 6 | 3 | 1,368 |
| 9 | 4 | 1,026 |
| 1,020 | 228 | 18 |
| 1,023 | 342 | 12 |

The `1,020` case matters: `D(v)` is constrained by divisibility, so using a simple “one-third plus one” formula everywhere would be incorrect. The current implementation handles this.

The convenience functions `encode_blob`, `recover_blob` and `recover_segment` correctly sit around the GP-defined transformations. They manage arbitrary blob lengths, select a deterministic threshold from surplus shards, handle empty inputs and check zero padding before trimming.

### Recovery and authentication

Erasure recovery does not authenticate data. Authentication occurs when `recover_import` verifies the resulting segment against the committed export root.

The analysis reproduced a case containing five valid shards and one corrupt systematic shard. The convenience function selected the systematic set, and import verification rejected the result. Selecting the valid parity subset succeeded. H.6 assumes valid input chunks. The parked peer acquisition layer follows CE139 with a CE140 retry using individually proven chunks if reconstructed segment/proof verification fails. The feature branch retains deterministic recovery for caller-supplied shards; automatic peer acquisition is a stub.

## Distributed availability implementation

The feature branch retains local metadata, artifact storage and verified import access for Chapters 15–17. Automatic peer acquisition, availability request serving and staged wire submission resume on `az-jamnps`.

| Capability | Implementation | Boundary |
|---|---|---|
| **Acquiring imports** | Verified local imports/full exports; explicit peer-acquisition stub | Missing local data remains retryable. CE148/139/140 requests, bounds and peer retries are parked on `az-jamnps` |
| **Original assuring set** | Source records preserve validator order, core, guarantor identities and registration/assurance block references | Historical metadata is reconstructed in bounded batches only when retained context suffices; unavailable records are isolated and otherwise remain unavailable |
| **Availability artifacts** | Encoded bundle chunks, export/proof-page rows and outer co-paths persist before report readiness | Each successful report attempt encodes one `(package hash,v)` artifact set |
| **Chunk proofs** | Appendix E.2 well-balanced traces, complete-row, audit-chunk and combined segment-chunk verification | Root-first proof order, singleton hashing, exact dimensions and indexes are checked |
| **Chunk distribution** | Local assigned-row readiness remains available; automatic acquisition and serving are stubs | No availability peer worker or wire codecs are active on this feature branch |
| **Availability eligibility** | Canonical source lookup follows the selected branch and historical peer identities | Builder-provided mappings do not establish chain-backed metadata; local retention expiry is not a consensus rule |
| **Retention** | Atomic versioned records, audit payloads until confirmed assurance finality, segment rows for at least 672 epochs | Explicit trusted-finality confirmation authorizes pruning; parent-finalization calls retain data. Active requests, incomplete sharing context and shared data remain protected |
| **Transport** | Pre-feature block transport restored; added v1 implementation is parked on `az-jamnps` | No new availability protocol is advertised here; future wire entry points explicitly reject calls |
| **Assuring and auditing** | Verified local storage, proofs and readiness | Peer data services are deferred; full guarantee coordination, assurance voting, audit selection and judgment production remain Chapters 15–17 |

The implementation is in [availability calculations](/Users/arjan/Development/pyjamaz/pyjamaz/availability.py), [storage](/Users/arjan/Development/pyjamaz/pyjamaz/d3l.py), [runtime data services](/Users/arjan/Development/pyjamaz/pyjamaz/runtime/availability.py) and [transport](/Users/arjan/Development/pyjamaz/pyjamaz/transport/protocol_jamnp_s.py). Retained bundle-chunk hashes and co-paths permit long-lived CE140 proofs after audit payload deletion.

The PDF also describes preparing distributions for two differently sized validator sets around an epoch change. The calculations can be invoked with different `v` values; automatic dual preparation remains a deferred reward optimization.

## Verification and confidence

The current parking change has dedicated regressions for local import/assigned-row access, retryable missing data, no peer calls, explicit wire stubs, local-only startup and successful refinement after local data arrives. Historical peer and QUIC integration tests are retained on `az-jamnps`, rather than collected against the stubs.

The parking regression run passed **863 tests with ten skips and 14 known expected failures**, plus **four recovered-import tests with the Graypaper interpreter**. GP calculation files, canonical bundle encoding, source storage, constants and deviation checks are unchanged. The ten skips include the eight previously deferred batch-CLI tests. Existing uncommitted user edits were preserved and excluded from the parking commit.

Before networking was parked, the implementation regression run produced:

- **730 passed, two skipped and 14 expected failures** across recovery, refinement, hostcalls, reports, traces and submission/artifact/storage/lifecycle tests, including unchanged transport regression tests. This extends the earlier 497-pass and 693-pass baselines.
- **Six additional passes with the Graypaper interpreter** for local and peer recovered-import integration through the real PVM.
- **17 transport tests**, included in the 693 passes, cover genuine QUIC exchanges. The six-node integration persists source metadata, corrupts CE139 responses, recovers through CE140 and consumes imports through real PVM `fetch` selectors 5/6, requiring identical bundle/report bytes to complete stored exports.
- Byte-for-byte encoding and systematic/parity/mixed recovery against **12 pinned Tiny and Full erasure vectors**.
- Recovery round trips for **340 validator counts**.
- Proof-page tests around 64-leaf boundaries and at the 3,072-export limit.
- Tests for malformed proofs, noncanonical encoding, nonzero padding, corrupt storage, retries and equivalent reports from recovered versus complete exports.
- Lifecycle tests cover successful/failed commits, historical guarantors and resized assurer sets, missing-source backfill, assurance reconstruction, fork selection, active requests, 672-epoch boundaries and real finalization.
- Local-fix regressions cover finalized-head restart lookup, bounded/yielding history replay, restored historical state, isolated missing records, fabricated roots, retained local provenance, corrupt complete-export retries, matching assurance registrations and delayed trusted finality. The final focused storage/lifecycle check passed 75 tests after the last guard adjustment.

An additional broader run found seven stale tests in the pre-existing untracked `test/test_fuzzer_refinement_batch.py`: they require an absent `fuzzer traces --results-file` option. That batch-CLI feature is outside this change. Existing reference expectations were not rewritten.

The [erasure tests](/Users/arjan/Development/pyjamaz/test/test_erasure.py), [import-recovery tests](/Users/arjan/Development/pyjamaz/test/test_import_recovery.py), [lifecycle tests](/Users/arjan/Development/pyjamaz/test/test_availability_lifecycle.py) and [network-deferral tests](/Users/arjan/Development/pyjamaz/test/test_availability_network_deferred.py) support the local path. The peer/PVM and QUIC tests remain on `az-jamnps`.

The 340-count check is round-trip evidence, not 340 independent byte-level reference oracles. Likewise, the availability-root construction test independently assembles the structure but shares the native erasure backend. Additional external golden outputs for complete `B`, `A` and `Ξ` calculations would strengthen the conformance evidence.

The 14 expected failures are documented conflicts in upstream report vectors: those vectors expect acceptance despite inconsistent export counts. The tests first verify the implementation’s rejection, then mark the original acceptance expectation as a known conflict. They are not 14 new failures caused by recovery.

## Overview

| Area | Overall status |
|---|---|
| **Appendix H mathematical transformations** | **Implemented**, with native-backed field arithmetic and substantial test evidence |
| **Chapter 14 package rules and report calculations** | **Implemented**, retaining the selected PR #563 exception and authorization-first ordering |
| **Local recovered imports into refinement** | **Implemented and integration-tested** |
| **Production bundle RPC ingestion** | **Implemented**, including import justifications and requested cores |
| **Distributed shard acquisition, proofs and distribution** | **Proof calculations retained; peer acquisition and wire serving stubbed; prototype parked on az-jamnps** |
| **Historical metadata and local availability lifecycle** | **Partially complete locally**; candidate-finality safety, legacy-index migration and missing-header/body retry fixes remain deferred |
| **Complete honest-assurer and auditor operation** | **Outside this change: Chapters 15–17 coordination, voting and judgments** |

## Recommendations

1. Keep networking deferred on `az-jamnps`. Review its known findings and PR #170 before resuming; connect trusted finality only after fixing the current candidate-commit guard.
2. Connect the existing data-readiness services to the remaining Chapters 15–17 coordination, assurance and audit workflows.
3. Add independent external golden `B`, `A` and full-report outputs when available. Current root-structure checks share the native erasure backend; the pinned erasure vectors provide an independent oracle for that backend.
4. When resuming the parked v1 work, keep aioquic pinned to 1.3.0 while its mutual-TLS/receive-window hooks use private interfaces, and rerun the QUIC identity/framing/flow-control suite on upgrades.
5. Evaluate large-package throughput before adding optimizations or simultaneous preparation for differently sized validator sets. Both remain deliberately deferred.

The certificate and genesis-hash requirements of the v1 prototype apply to `az-jamnps`. The current feature branch retains the pre-feature CLI/certificate behavior.

## Networking parking and comparison with PR #170

The feature branch parks networking in `c601e752`. The local `az-jamnps` branch is based on that commit and restores the original prototype in `6afb2557`. Its tracked tree matches the pre-parking `5758388a` snapshot exactly. This preserves a separate restoration commit for future review, cherry-picking or merging. The three previously deferred local fixes remain reverted on both branches; this task does not restore them.

Comparison target: [PR #170](https://github.com/JAMdotTech/pyjamaz/pull/170), frozen at `d0ee77ed3f141d6e2354b6008f6ac1e1bc2e691a` on its `jam-nps` branch. The PR was open/unmerged when inspected. This is a source review of its published code, not a claim that its full older application/dependency stack was executed. The parked prototype's QUIC, peer-acquisition and wire-submission suites were executed separately: **37 passed**, including genuine QUIC and recovered-import/PVM integration.

The two efforts overlap in purpose but are different implementations, with different protocol targets and different levels of completion:

| Area | PR #170 | Parked az-jamnps prototype | Assessment |
| --- | --- | --- | --- |
| Protocol target | `jamnp-s/0/...`; broader networking effort with handlers through CE145 | Pinned v1 `jamnp-s/1/...`, focused on block transport and CE133/137-140/146-148 availability | PR #170 needs a version/schema review before reuse under the selected v1 policy; these are not interchangeable implementations |
| Organization | Separate connection, peer registry, validator manager, stream manager and per-stream handlers | A 653-line transport module plus availability runtime and wire codecs | PR #170 has clearer transport/stream organization; the parked implementation would benefit from a small split when networking resumes |
| Stream framing | Shared manager maintains per-connection/per-stream buffers, lengths, resets and FIN handling | Per-stream framed reader with limits, FIN/reset/cancellation handling and tests | Both address the same transport concerns; the parked version has stronger demonstrated regression coverage in this comparison |
| Peer topology | Current/previous/next validator neighbor selection, connection ownership and retry machinery | Availability requests resolve peers from retained source validators/guarantors; no equivalent full grid manager | PR #170 has broader topology functionality; it should be reviewed rather than rebuilt blindly |
| Availability data | CE137-140 handlers contain placeholder payloads and do not integrate actual stored availability commitments | Uses real retained artifacts, source dimensions, Merkle verification, complete-segment requests, coded recovery and proven-shard retry | The parked implementation is materially more complete for Chapter 14 availability correctness |
| Submission | CE133 decodes a package and checks extrinsic hashes before queuing it | Binds staged authorization to package/core/state and carries canonical bundles, imports and proofs | The parked path has stronger authorization ordering, core preservation and bundle integration |
| Identity checks | Extracts the peer key and compares an expected key when present; the handshake path does not reject a missing peer certificate | Requires an Ed25519 peer certificate and validates its key-derived single DNS SAN, with expected-key and wrong-identity tests | The parked path has stronger explicit identity validation for its v1 target; neither implementation is declared fully conformant |
| Automated evidence | No test files added/changed by the PR diff; its broader runtime was not rerun here | Added malformed-frame/proof/identity, cancellation, loopback QUIC and real recovered-import/PVM tests; 37 focused tests pass on the parked branch | Better demonstrated availability test coverage in the parked work; test counts alone do not prove protocol conformance |

Concrete source examples:

- PR #170's [CE137 handler](https://github.com/JAMdotTech/pyjamaz/blob/d0ee77ed3f141d6e2354b6008f6ac1e1bc2e691a/pyjamaz/transport/jamnp_s/protocol/ce137.py#L36) splits responses into thirds and serves an empty bundle, ten empty segment entries and an empty justification. Its [CE139](https://github.com/JAMdotTech/pyjamaz/blob/d0ee77ed3f141d6e2354b6008f6ac1e1bc2e691a/pyjamaz/transport/jamnp_s/protocol/ce139.py#L38) and [CE140](https://github.com/JAMdotTech/pyjamaz/blob/d0ee77ed3f141d6e2354b6008f6ac1e1bc2e691a/pyjamaz/transport/jamnp_s/protocol/ce140.py#L36) handlers likewise construct empty shard/proof placeholders. Registering these handlers does not establish a working availability service.
- Its [CE133 acceptor](https://github.com/JAMdotTech/pyjamaz/blob/d0ee77ed3f141d6e2354b6008f6ac1e1bc2e691a/pyjamaz/transport/jamnp_s/protocol/ce133.py#L60) stores only `msg.work_package`, discarding the decoded message's `core_index`, and then queues the package/extrinsics without the parked implementation's staged authorization binding.
- The [stream manager](https://github.com/JAMdotTech/pyjamaz/blob/d0ee77ed3f141d6e2354b6008f6ac1e1bc2e691a/pyjamaz/transport/jamnp_s/stream_manager.py#L14) and [validator manager](https://github.com/JAMdotTech/pyjamaz/blob/d0ee77ed3f141d6e2354b6008f6ac1e1bc2e691a/pyjamaz/transport/jamnp_s/validator_manager.py#L161) provide useful architectural separation and broader topology handling.
- Its [handshake path](https://github.com/JAMdotTech/pyjamaz/blob/d0ee77ed3f141d6e2354b6008f6ac1e1bc2e691a/pyjamaz/transport/jamnp_s/connection.py#L139) checks a key only when a certificate is present. The [network configuration](https://github.com/JAMdotTech/pyjamaz/blob/d0ee77ed3f141d6e2354b6008f6ac1e1bc2e691a/pyjamaz/transport/jamnp_s/network.py#L97) targets protocol version 0. This assessment accounts for that older target rather than treating every v1 difference as an original defect.

Quality conclusion: PR #170 is the better reference for organizing a broader networking subsystem. The parked prototype is the stronger implementation of the availability data flow, verification and relevant tests. Neither is a complete production-ready networking solution. When this work resumes, reuse the existing GP calculations/storage/proof tests, consider PR #170's stream and connection separation, update the wire behavior to the pinned v1 target, and address the parked prototype's known access-policy, catch-up, response-limit, key-pinning and checkpoint findings before claiming conformance.
