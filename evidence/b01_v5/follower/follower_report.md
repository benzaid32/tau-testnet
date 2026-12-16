# B01 v5 independent follower report

## Result

Passed: 14 checks, 0 errors. Total wall time: 798.736710500 seconds.

The final structured result is `follower_results.json`. Full child-process logs and timings are in `follower_run.txt`.

Environment and identities:

- Repository: `tau-testnet-b02`, commit `2cd0188867f111bae7fe68c30756175ab3bef316`.
- Native binding: `tau-nanobind 0.8.6`.
- Original `proof.py` SHA-256: `8c40cced2e94bf0eb441476b99df508a3bfc9f1300bf0c444f0c6874ee1f6bde`.
- Final `follower_probe.py` SHA-256: `fd3b232a3f9f0afe67bc4695967651ee940716cf12111abf6fff35cb399f9ddc`.
- Split body: 2,734 characters, SHA-256 `2487cba15e3224357370a360ddbed19f64e68d3a6193d0dde25fcce9f2a16a02`.
- Allowance body: 18,028 characters, SHA-256 `2babc07140f1329fbdd78241938a88843dd17628ce417b7d0491dafdc2e43b59`.

Both bodies are loaded directly from the original `proof.py`.

## Scope

This is evidence for current op-0 Tau evaluation with the B01 input map on the real node path. It is not evidence for B01 settlement, automatic sweeps, or new record roots.

The proposer uses real `sendtx` and `createblock`. Each block is serialized as canonical JSON. A separate follower process with a separate SQLite database reconstructs it with `Block.from_dict` and imports it through `process_new_block`. No proposer commit artifact crosses that boundary. Every observed follower commit-artifact claim returned `artifact_present: false`.

The proposer, side-branch proposer, follower, and restart use distinct processes and databases. Temporary databases and genesis files stay under a temporary directory in `follower` and are removed after the run.

## Checks

1. Split install canonical state matches the independent follower.
2. Split transfer canonical state matches the independent follower.
3. The split follower had no proposer commit artifact.
4. Split worker payment outputs match proposer and follower: `o200=20`, `o204=30`, `o208=50`.
5. The one-block-longer side branch won the tiny reorg.
6. Post-reorg canonical state matches side proposer and follower.
7. Replayed side-branch worker payment outputs match: `o200=200`, `o202=2`, `o203=4`.
8. Follower restart reconstructed the same canonical state.
9. Full block replay reproduced the same canonical state.
10. Full replay reproduced the side-branch worker payment outputs.
11. Allowance install canonical state matches the independent follower.
12. Allowance draw canonical state matches the independent follower.
13. The allowance follower had no proposer commit artifact.
14. Allowance worker payment outputs match proposer and follower: `o200=50`.

Canonical comparisons include the head hash and height, header and computed state hashes, application and consensus rule hashes, accounts hash, lifecycle meta hash, balances, and nonzero sequence numbers. Journal anchors and allocator epochs are reported but not compared because they are local execution anchors.

The split side branch ends at height 3, head `d689c27eeb3664cca562fc441a8c8f8c8e97f88de681ff7e4393c2e02981c6c8`. Restart and full replay reproduce that head and computed state hash `52b251e80f59c5ba2911d0ebd0f075b1b9d0a69ff8b50bbe92b0a7201e3b644e`.

The allowance case ends at height 2, head `0afc9fd4831dc940fd0548f55755e91657b6c2d1bc64c93f19f25a9b8c1c0852`, with computed state hash `9379b41c2b8dcc573f517c9105e6b556985b39267218becc083bf80d8749229d` on both sides.

## Local adaptations and disclosures

- Windows worker transport: main uses `pass_fds` and `select.poll`, which are unavailable on Windows. The probe substitutes a loopback TCP result channel. The repository's worker process, request frames, native evaluation, and response protocol remain in use. This adaptation does not change a Tau verdict or canonical state value.
- Shared-rule limits match `node_measure.py`: 100 occurrences, 100,000 total nodes, 8,192 rule nodes, depth 128, 262,144 rule bytes, and width 384. `MAX_CUSTOM_INPUT_STREAMS` is 64.
- Exact-text shape relaxation is supported by the probe but was false for both successful split and allowance runs. Neither exact text needed that relaxation.
- Split uses the node defaults: admission, communication, and mining budgets of 60 seconds, with a 600-second validation ceiling.
- The first allowance attempt failed at install with `ADMISSION_TIMEOUT` after the default 60 seconds. The final allowance-only run uses 180-second admission, communication, and mining budgets. Its validation ceiling remains 600 seconds. Split does not use these larger budgets.
- These are probe-local in-memory or environment adaptations. No repository source file, `node_measure.py`, `proof.py`, design, or public evidence file was edited.

## Timings

All values are seconds. `process_wall_s` includes child startup and shutdown. Admission and block timings are measured at the node call sites.

| Process | Process wall | Startup/authority | Operation timings |
|---|---:|---:|---|
| Split proposer | 83.603643 | 1.236947 | Install admission 24.347167; install createblock 26.822997; transfer admission 26.100902; transfer createblock 0.668116 |
| Split side proposer | 68.094294 | 1.543799 | Install import 27.512333; composition admission 32.026380; composition createblock 0.939791; empty createblock 0.486961 |
| Split initial follower | 38.814388 | 1.905663 | Install import 34.972305; transfer import 0.294493 |
| Split reorg follower | 82.646726 | 1.822179 | Imports 34.782483, 0.365205, 43.581742, and 0.032140 |
| Split restart/replay | 83.145467 | 40.791841 | Full replay 40.715656; replay returned `ok=true` and stopped at block 3 |
| Allowance proposer | 336.259835 | 2.314937 | Install admission 110.137306; install createblock 105.010357; draw admission 108.799589; draw createblock 1.481047 |
| Allowance follower | 103.792879 | 2.173428 | Install import 98.608643; draw import 0.613925 |

## Canonical block serialization

| Block | Bytes | SHA-256 |
|---|---:|---|
| Split install | 4,096 | `3a2150791e3e7dece6cc327185a5161a7b917a7b577cf212691e586a273926b4` |
| Split transfer | 2,770 | `893b9b18643eb87b5faf6cbe9ece8c695fc0dd373bdcd058cfbb5b90add6b796` |
| Split side transfer | 2,771 | `cce3f552747a5fd396142839fd75cb0962382a5a3d21473fa611d2d735ce11f6` |
| Split side empty | 825 | `417e88ec15edd1182815ecfdea62e220dfdf2117721b72d6f22cf8da22a85de4` |
| Allowance install | 19,390 | `af704683acb918c34f87eb32e88d9218be92296ec283b31f24d1b61baea45b1e` |
| Allowance transfer | 2,995 | `38efd174af62c9118ace92e37f75e64dbc6923687fa49f5d2c0b547cfacf7343` |

## Development errors and final status

An earlier run stopped at restart comparison because restart materialized zero sequence entries for the miner and receiver. Accounts hash, computed state hash, balances, rules hashes, lifecycle hash, and head already matched. The comparison now removes only zero-valued sequence entries. Nonzero sequences and every consensus hash remain exact comparisons.

The next run completed all ten split checks, including restart and full replay, then stopped at allowance install with the disclosed 60-second `ADMISSION_TIMEOUT`. The final run used the disclosed allowance-only 180-second budgets and completed all 14 checks. The final result's `errors` array is empty.

## Limits

This is a small local test network with one validator, fixed test keys, short chains, and one-block-longer side-branch evidence. It does not measure a multi-validator public network. Proposer and follower run the same repository version; independence here means separate processes, databases, canonical block serialization, and no proposer commit artifact, not separate node implementations.
