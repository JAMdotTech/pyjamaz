# Graypaper 0.8.1 implementation report

**Baseline** `750c1f16` / `v0.3.10-gp0.8.0`

**Protocol** GP 0.8.1, [tagged Graypaper diff][gp] and [release PDF][pdf]

**Conformance corpus** [Vector PR #117](https://github.com/jam-conformance/jam-test-vectors/pull/117), pinned to [`af667627ba4bb26baf214d1ac049ba4d202ba2c8`][vectors]

The update uses GP 0.8.1 genesis or checkpoints in a separate database. The app
reports GP `0.8.1` and package version `0.4.0`. The GP-versioned database path is
`db-gp0.8.1`. Use the baseline release to read GP 0.8.0 chain data.

## Signing, codec, and block validation

| Graypaper requirement | Implementation and code | Evidence |
|---|---|---|
| §3.8.2 and G.1–G.5. Ed25519 verification and draft-35 Thin and Ring proofs. [#541](https://github.com/gavofyork/graypaper/pull/541) [#550](https://github.com/gavofyork/graypaper/pull/550) | The [0.7.3 binding][binding] uses `ark-vrf=0.6.2` and the existing Zcash SRS, verified byte-identical to the upstream SRS. The [binding code][binding-source] uses checked proof decoders, accepts 32-byte seeds and fills invalid ring-member positions with the suite padding point. The client uses it for the [key wrapper](../pyjamaz/signing.py#L82), [seals](../pyjamaz/models/block.py#L422), [entropy](../pyjamaz/state/components.py#L153), and [tickets](../pyjamaz/runtime/extrinsics.py#L28). | All 14 [native tests][binding-tests] and 31 native subtests passed against 0.7.3. Tiny and full [Safrole](../test/test_safrole.py) and the [ring context tests](../test/test_ring_context_cache.py) passed. The existing Zebra binding accepted all 196 [ZIP 215 vectors](../test/test_keypair.py). |
| (6.14)–(6.16). Null validator and pending-set rotation. [#543](https://github.com/gavofyork/graypaper/pull/543) | The [Safrole filter](../pyjamaz/state/components.py#L543) sets the null Ed25519 byte to `02` and zeroes the remaining key bytes. Epoch marks serialize the same filtered entries. The [Safrole conformance enum](../pyjamaz/models/stf_output.py#L129) uses the corpus label `useless_ticket` for an unretained ticket. | [Pinned Safrole corpus][safrole], including the new-offender, padding, prior-ring and useless-ticket cases. |
| C.21 and (11.11)–(11.17). Parent-bound assurances. [#562](https://github.com/gavofyork/graypaper/pull/562) [#574](https://github.com/gavofyork/graypaper/pull/574) | The [wire model](../pyjamaz/models/block.py#L274) encodes bitfield, index and signature. [Block import](../pyjamaz/state/components.py#L806) verifies against the candidate parent and prior validator set. [Production](../pyjamaz/app.py#L1131) signs each validator's combined core bits and the [queue](../pyjamaz/runtime/extrinsics.py#L153) carries the signing parent. | [Assurance STF and wrong-parent test](../test/test_assurances.py) passed. The former wrong-anchor fixture now expects `bad_signature`. |
| (12.35)–(12.39), §I.4.4. Preimage extrinsic limits. [#567](https://github.com/gavofyork/graypaper/pull/567) | The [encoder](../pyjamaz/models/block.py#L262), [decoder](../pyjamaz/models/block.py#L593), [validator](../pyjamaz/state/components.py#L2019), and [producer](../pyjamaz/runtime/extrinsics.py#L166) enforce 256 entries and 32 MiB of raw data. The producer keeps eligible excess for subsequent blocks. [Transport settings](../pyjamaz/settings.py#L24) set a 64 MiB binary fuzzer frame limit and a [48 MiB WebSocket limit](../pyjamaz/settings.py#L57) to accommodate base64. | [Count, aggregate-size, and frame tests](../test/test_preimages.py) passed, including a 32 MiB fuzzer codec round trip and aggregate-overflow rejection on encode and decode. |
| C.6, D.2 C(13), (13.2), (13.6), (13.13). Validator statistics. [#564](https://github.com/gavofyork/graypaper/pull/564) [#565](https://github.com/gavofyork/graypaper/pull/565) | The [activity codec](../pyjamaz/models/state.py#L1178) encodes six compact naturals, including byte totals above U32. [Reporter accounting](../pyjamaz/state/components.py#L1954) tests each post-state validator's Ed25519 key for membership. Payload bytes and per-recipient provision totals already matched the rules. | [Statistics STF and large-counter regression](../test/test_statistics.py) and the refreshed project statistics binary passed. |
| (4.2)–(4.3), (5.4)–(5.7), (11.2), C.17 and C.30–C.32. Canonical layout. [#537](https://github.com/gavofyork/graypaper/pull/537) [#560](https://github.com/gavofyork/graypaper/pull/560) [#575](https://github.com/gavofyork/graypaper/pull/575) | The [extrinsic layout and hash](../pyjamaz/models/block.py#L603) and [work-report codec](../pyjamaz/models/common.py#L569) already placed authorization gas before the trace and the [guarantee codec](../pyjamaz/models/common.py#L634) already used a length-prefixed list with U16 credential indices. Assurance encoding in the hash now follows C.21. | [Binary codec checks](../test/test_codec.py) passed for both profiles. |
| (11.32)–(11.33), (14.6)–(14.10), §I.4.4. Work limits and gas profiles. [#563](https://github.com/gavofyork/graypaper/pull/563) [#587](https://github.com/gavofyork/graypaper/pull/587) [#589](https://github.com/gavofyork/graypaper/pull/589) | The existing [report checks](../pyjamaz/state/components.py#L1287) validate inclusive limits, export equality, and the declared bundle length. Local construction also enforces the encoded bundle size. The [constants](../pyjamaz/graypaper_constants.py#L10) and [bundle construction](../pyjamaz/availability.py#L187) distinguish the 13,791,360-byte input budget from the 13,904,950-byte serialized bundle. Full gas budgets are 47M, 235M, 23.5B, and 16.45B. Tiny pins 10M, 50M, 1B, and 20M. Fuzz inherits the full per-report and authorization limits and uses 5.875B Refine and 799M block gas (47M per core × 17 cores). | [Report validation tests](../test/test_reports.py) passed, including the 14 corrected former xfails and both export-count rejection cases. [Fuzz profile update](https://github.com/jam-conformance/jam-fuzzing/pull/237) |
| (11.33), (11.37). Fixture rejection IDs. [#563](https://github.com/gavofyork/graypaper/pull/563) | The [report rejection enum](../pyjamaz/models/stf_output.py#L236) matches the [pinned ASN.1 schema][reports]. [Expired lookup anchors](../pyjamaz/state/components.py#L1035) yield `lookup_anchor_not_recent`. The assurance, Safrole and preimage enums match their fixture schemas. | The tiny and full [report STF tests](../test/test_reports.py) checked rejection outcomes and state. |

## Junior services and accumulation

| Graypaper requirement | Implementation and code | Evidence |
|---|---|---|
| §9.5 (9.11), (9.3), D.2 and B.5.3. Junior accounts and supervisor identity. [#539](https://github.com/gavofyork/graypaper/pull/539) | [Service accounts](../pyjamaz/models/state.py#L332) persist supervisor ID, creation slot and protected balance, including in the [`info` response](../pyjamaz/hostcalls/general.py#L338). [Effective supervisor](../pyjamaz/models/state.py#L626) checks the creation slot. [Service host calls](../pyjamaz/hostcalls/accumulate.py#L249) enforce authority and balance rules when creating, modifying or ejecting services. | [Recycled supervisor ID](../test/test_accumulation_merge.py#L358) and [pinned junior service vectors][accumulate] passed. |
| (12.14), (12.17)–(12.23), B.4 and C.36. Transfer and merge rules. [#539](https://github.com/gavofyork/graypaper/pull/539) | [Deferred transfers](../pyjamaz/models/common.py#L720) carry a destination-balance flag set by [`transfer`](../pyjamaz/hostcalls/accumulate.py#L431). The [invoker](../pyjamaz/hostcalls/invocation.py#L161) tracks credits and checkpoint state. [Round scheduling](../pyjamaz/state/components.py#L2356) defers transfers that conflict with supervisor execution. The [round collector](../pyjamaz/state/components.py#L2483) uses modified-account sets and keeps gas and [eligible provisions](../pyjamaz/state/components.py#L2585) on conflict. The [account merge](../pyjamaz/state/components.py#L2633) installs the replacement account after same-round ejection. | 72 tiny and 72 full Accumulate cases passed, including recreation, discarded junior outputs and preserved provisions. [Merge tests](../test/test_accumulation_merge.py) cover conflict and output merging. The [savepoint test](../test/test_state_copy_isolation.py#L193) covers rollback isolation. |
| §9.4, (12.19)–(12.20), B.5.3. Privilege ownership. [#558](https://github.com/gavofyork/graypaper/pull/558) [#571](https://github.com/gavofyork/graypaper/pull/571) | [Bless](../pyjamaz/hostcalls/accumulate.py#L32) implements keep-current sentinels, role ownership and duplicate-record rejection. Privilege changes from the manager take precedence when combining accepted round results. | [Host-call fixtures](../test/test_hostcalls_accumulate.py) and pinned `bless_from_non_manager` cases passed. |
| (9.3), (9.8), (12.6), B.5.3 and D.2. Request and footprint bounds. [#542](https://github.com/gavofyork/graypaper/pull/542) [#545](https://github.com/gavofyork/graypaper/pull/545) [#565](https://github.com/gavofyork/graypaper/pull/565) [#581](https://github.com/gavofyork/graypaper/pull/581) | [State keys](../pyjamaz/state/base.py#L109) and [preimage host calls](../pyjamaz/hostcalls/accumulate.py#L249) reject preimage request lengths at or above `2^32 − 2`. [Write](../pyjamaz/hostcalls/general.py#L247) and [solicit](../pyjamaz/hostcalls/accumulate.py#L614) check footprint bounds before accepting changes. [Forget](../pyjamaz/hostcalls/accumulate.py#L671) retains the blob when deleting an empty request history. [Queue dependency creation](../pyjamaz/accumulation.py#L8) uses a set union. | [General](../test/test_hostcalls_general.py) and [accumulation](../test/test_hostcalls_accumulate.py) ABI fixtures and the pinned `preimage_len_bound` cases passed. |

## PVM, refinement, and availability

| Graypaper requirement | Implementation and code | Evidence |
|---|---|---|
| A.1–A.2, A.35 and §A.9. Instruction decoding and terminal state. [#554](https://github.com/gavofyork/graypaper/pull/554) [#559](https://github.com/gavofyork/graypaper/pull/559) [#588](https://github.com/gavofyork/graypaper/pull/588) | Added the four-byte jump-table entry-width check to the [decoder](../pyjamaz/pvm/types.py#L189), alongside the existing instruction and entry-count caps. [Register analysis](../pyjamaz/pvm/gas_model.py#L149) and the interpreter backends mask the third register operand. The VM clears the gas-paid flag on halt or panic. Prior `cmov` destination accounting already matched. | [PVM code and instruction suites](../test/test_pvm_code_limits.py) passed across all four backends. |
| B.4, B.6 and §§B.5.2–B.5.3. GP 0.8.1 host ABI. [#530](https://github.com/gavofyork/graypaper/pull/530) [#539](https://github.com/gavofyork/graypaper/pull/539) | Added `compile=9` and `supervisor=29` and shifted `machine` through `provide` to 10–28. The [Refine context](../pyjamaz/hostcalls/models.py#L152) and [host functions](../pyjamaz/hostcalls/refine.py#L120) support memory and historical compilation, separate module and machine handles, and limits of 128 and 63. Expunging a module preserves its existing machines and reserves the handle until they are gone. | [Compile, expunge and capacity tests](../test/test_pvm_code_limits.py#L106) passed. Pinned traces use the new guest ABI. |
| A.38, A.48, B.2/B.6/B.11 and B.14–B.17. Host gas and exit outcomes. [#533](https://github.com/gavofyork/graypaper/pull/533) [#538](https://github.com/gavofyork/graypaper/pull/538) | [Host charging](../pyjamaz/hostcalls/__init__.py), [heap growth](../pyjamaz/hostcalls/general.py#L20), and [unknown-call handling](../pyjamaz/hostcalls/general.py#L616) drain gas to zero when unaffordable. An unknown call still writes `WHAT` to register 7. [Invocation](../pyjamaz/pvm/invocation.py) preserves the calling PC on host-call panic. | [Heap gas tests](../test/test_grow_heap.py), [unknown-call regression](../test/test_pvm_code_limits.py#L185), and the rebuilt AOT cache smoke passed. |
| A.41–A.42, B.1/B.5/B.9 and 14.14. Full blobs and Refine error precedence. [#557](https://github.com/gavofyork/graypaper/pull/557) [#568](https://github.com/gavofyork/graypaper/pull/568) [#582](https://github.com/gavofyork/graypaper/pull/582) | The [initializer](../pyjamaz/pvm/types.py#L340) decodes opaque metadata. [Host invocations](../pyjamaz/hostcalls/invocation.py#L351) pass the full code blob and enforce the applicable size cap, including 196,608 bytes for Is-Authorized. The [report builder](../pyjamaz/refinement.py#L25) preserves an execution error before checking export count or output size and inserts the declared zero segments. | [Metadata-boundary and error-precedence regressions](../test/test_fuzzer_refinement.py) passed. |
| 14.19 and Appendix H.3. Erasure coding and empty exports. [#580](https://github.com/gavofyork/graypaper/pull/580) [#583](https://github.com/gavofyork/graypaper/pull/583) | The [erasure binding](../pyjamaz/erasure.py#L15) already matches the corrected padded evaluation points. Existing [availability commitments](../pyjamaz/availability.py#L187) use a zero segment subtree per validator when there are no exports. | All 12 [pinned erasure vectors][erasure] matched byte for byte. The [independent commitment test](../test/test_fuzzer_refinement.py#L371) now exercises zero and nonzero export counts. |
| §17.3 (17.14). 16-bit audit-tranche comparison. [#534](https://github.com/gavofyork/graypaper/pull/534) | Deferred to the implementation of the [audit pipeline](../pyjamaz/runtime/pipelines/audit.py), which is an empty stub. | The existing runtime exposes no audit-tranche transition to test. |

## Cutover and verification

- [requirements.txt](../requirements.txt) pins `bandersnatch-vrfs==0.7.3` from
  [native revision `97b25d4`][binding]. It uses ark-vrf 0.6.2 and PyO3 0.30.1,
  with Python 3.11 as the minimum for the binding. The commit checks used the
  installed 0.7.3 package on CPython 3.13.
- Earlier cross-platform wheel checks used Bandersnatch 0.7.2 and ark-vrf 0.6.0.
  Those wheels installed and derived a key on CPython 3.13 on macOS arm64 and
  Linux amd64 and arm64. The [0.7.2 release workflow][binding-ci] passed after
  switching to the runner and image from the previous successful i686 build.
- Use the [version setting](../pyjamaz/settings.py#L4), [database default](../pyjamaz/cli.py#L51),
  and [fuzzer handshake](../pyjamaz/fuzzer/v1/target.py#L103) to identify the cutover.
  The old bundled Doom checkpoint uses GP 0.8.0. The [benchmark launcher](../scripts/refine-bench/run_bench_refine_corevm.sh)
  now requires a fresh GP 0.8.1 checkpoint. The legacy test service was checked
  against its host-call IDs and uses calls that retained their encoding.
- Regenerated the [dev](../pyjamaz/data/chainspecs/dev-spec.json) and
  [Docker](../pyjamaz/data/chainspecs/docker-spec.json) chainspecs using draft-35 keys
  and the bootstrap guest from the pinned GP 0.8.1 genesis vectors. Both specs
  initialized through the [CLI regression](../test/test_cli.py#L34) and produced
  and imported a first block. [Docker Compose](../docker-compose.yml#L7) uses
  version-specific volumes. The [bootstrap builder](../scripts/bootstrap_builder.py#L57)
  and [registry lookup](../pyjamaz/rpc/rpc.py#L205) follow the bundled guest's
  instruction encoding and storage keys. A smoke run through Refine and
  Accumulate created and registered a service and queued its code preimage.
  The full demo over a live six-node RPC network was outside that smoke run.
- The complete CPython suite against Bandersnatch 0.7.3 passed **1,056 tests**
  with 5 skips and 13 passing subtests. Earlier pinned codec and STF checks
  passed **334 tiny tests** and **326 full tests**, with 18 tiny-only skips in
  the full run. The focused PVM matrix passed
  **459** each on Graypaper and CPython and **475** each on Numba JIT and Numba AOT.
- Socket-enabled refinement checks passed. The Dockerfile's cache warming,
  bytecode compilation and source stripping passed the [cache-only smoke
  check](../scripts/check_numba_cache.py) in `python:3.13-slim-bookworm`
  containers on Linux amd64 and arm64. The complete Docker image build hit the
  Docker VM's storage limit during system dependency installation.
- Built the pyJAMaz 0.4.0 wheel and checked both chain specs and the
  `bandersnatch-vrfs==0.7.3` dependency in the wheel metadata. The planned
  pyJAMaz release tag is `v0.4.0-gp0.8.1`.

### Review and release

Review the changes before committing and pushing. Authorize the Bandersnatch
release separately through GitHub Actions. Pushing a release tag starts the
[workflow that uploads to PyPI][binding-workflow].

The earlier Bandersnatch release tags were pushed before the requested review, and
the GitHub release workflow published 0.7.2 to PyPI. The current binding pin
is the tagged revision from [Bandersnatch PR #19][binding-pr].

### Replay and rollback

Both the [local command](../pyjamaz/cli.py#L619) with strict ancestry and the
[fuzzer socket command](../pyjamaz/cli.py#L877) compared every posterior state
root across all **1,000** blocks in the [eight pinned suites][traces].

| Trace suite | Blocks | Local import | Fuzzer socket |
|---|---:|---|---|
| Fallback | 100 | Passed | Passed |
| Safrole | 100 | Passed | Passed |
| Storage and Storage Light | 200 | Passed | Passed |
| Preimages and Preimages Light | 200 | Passed | Passed |
| Fuzzy and Fuzzy Light | 400 | Passed | Passed |

A separate replay inserted a copy of Fallback block 2 with its 96-byte seal
zeroed and block 1's posterior state as the expected root. Both paths rejected
it, returned the root of block 1, and then accepted the unmodified block 2.
The socket client checked the parent through [GetState](../pyjamaz/cli.py#L993).
The state-store suite also checks [parent selection and discarded candidates](../test/test_state_store_changes.py#L76).

The tagged comparison also corrects the PVM invocation symbols in §A.6,
uses 1,020 validators in the §H erasure-rate example, and removes the generic
dictionary-subscript statement in §3.5. The existing invocation and erasure
selection already match the respective rules. These text changes add no
transition rules beyond the rows above.
[#536](https://github.com/gavofyork/graypaper/pull/536)
[#540](https://github.com/gavofyork/graypaper/pull/540)
[#566](https://github.com/gavofyork/graypaper/pull/566)

[gp]: https://github.com/gavofyork/graypaper/compare/v0.8.0...v0.8.1
[pdf]: https://github.com/gavofyork/graypaper/releases/download/v0.8.1/graypaper-0.8.1.pdf
[vectors]: https://github.com/jam-conformance/jam-test-vectors/tree/af667627ba4bb26baf214d1ac049ba4d202ba2c8
[safrole]: https://github.com/jam-conformance/jam-test-vectors/tree/af667627ba4bb26baf214d1ac049ba4d202ba2c8/stf/safrole
[accumulate]: https://github.com/jam-conformance/jam-test-vectors/tree/af667627ba4bb26baf214d1ac049ba4d202ba2c8/stf/accumulate
[reports]: https://github.com/jam-conformance/jam-test-vectors/blob/af667627ba4bb26baf214d1ac049ba4d202ba2c8/stf/reports/reports.asn
[erasure]: https://github.com/jam-conformance/jam-test-vectors/tree/af667627ba4bb26baf214d1ac049ba4d202ba2c8/erasure
[traces]: https://github.com/jam-conformance/jam-test-vectors/tree/af667627ba4bb26baf214d1ac049ba4d202ba2c8/traces
[binding]: https://github.com/JAMdotTech/py-bandersnatch-vrfs/tree/97b25d48b82d2dd93827ad77d0cbdc8ce8e3da2a
[binding-source]: https://github.com/JAMdotTech/py-bandersnatch-vrfs/blob/97b25d48b82d2dd93827ad77d0cbdc8ce8e3da2a/src/lib.rs
[binding-ci]: https://github.com/JAMdotTech/py-bandersnatch-vrfs/actions/runs/46431839773
[binding-pr]: https://github.com/JAMdotTech/py-bandersnatch-vrfs/pull/19
[binding-tests]: https://github.com/JAMdotTech/py-bandersnatch-vrfs/tree/97b25d48b82d2dd93827ad77d0cbdc8ce8e3da2a/test
[binding-workflow]: https://github.com/JAMdotTech/py-bandersnatch-vrfs/blob/97b25d48b82d2dd93827ad77d0cbdc8ce8e3da2a/.github/workflows/CI.yml
