# Bounty 01 v5 design evidence

This directory supports the design discussion on `IDNI/tau-testnet#34`.
It is not a B01 implementation and not a pull request.

Base: main `920e551cef6c77c93dd8d82570259a3bf7df28bf`.
Engine: Tau v0.8.6, tau-lang commit `0cfd91ba`.

Public reproduction: [CI run 49904892867](https://github.com/benzaid32/tau-b01-ci/actions/runs/49904892867) passed all jobs on mirror commit `cd7ecd00c1625f760821ca1d40bf776bfb1c41cc`. Fresh artifacts are attached to that run. The workflow pins the official Tau wheel by SHA-256. It does not rerun the follower, native settlement scenarios or universal royalty query.

## Evidence levels

- `proof.py`: direct native `realizable` and `valid` checks for the four exact payment texts.
- `escrow_proof.py`: 12 direct native checks for the original two-of-three work-escrow text, including alias and duplicate refusal and the exact four-leg payout.
- `uniqueness_proof.py`: the mandatory install uniqueness construction, a passing split proof and an expected-F ambiguous control.
- `rounding_proof.py`: four recorded native royalty checks, including universal floor bounds, maximum gross, zero share and an expected-F off-by-one control. The universal query took 5,978.534 seconds locally and is not rerun in CI.
- `stress/`: 16 original adversarial texts, 85 fresh-process direct calls, same-process history observations and disclosed Windows worker-spawn failures. Timeouts are no semantic verdict, not F results.
- `follower/`: 14 current-node op-0 checks with separate processes and databases, canonical block serialization, restart, replay and a one-block-longer reorg. This is not B01 settlement evidence.
- `settlement_prototype/`: five real-node scenarios through disclosed local hooks, with independent split and composition followers. This is not production integration, durable payment state, metering or full B01.
- `worker_measure.py`: real node `WorkerSession` measurements and output assertions.
- `node_measure.py`: real `sendtx` and `createblock` probes through the existing op-0 path. Its local shared-rule overrides and exact-text shape exceptions are disclosed in the public evidence.
- `scheduler_model.py`, `policy_model.py`, `payment_commitments.py`, `record_encoding.py`: executable host models. These are not Tau evaluation, main's real `o5` engine, B01 settlement, automatic-sweep implementation or a deterministic meter.
- `public/`: copies of the three issue comments.

The node probes do not implement B01 leg settlement, automatic sweeps, new install RPCs or payment-record roots. No file in this directory claims that they do.

## Reproduce the host model

Use Python 3.15 or later for the repository workflow:

```bash
cd evidence/b01_v5
python host_model_proof.py
```

Expected recorded result: 38 tests, 0 failures, 0 errors and 0 skipped, including one deterministic 10,000-case conservation sweep.
`host_model_results.json` contains the exact source hashes.

## Reproduce the public evidence files

```bash
cd evidence/b01_v5
python make_evidence.py
```

The generator reads the recorded raw results and writes the two evidence files in
`public/`. It asserts that every displayed hypothesis and conclusion is the exact
pair in the recorded formula.

## Rerun the native proof

Install the official `tau-nanobind` 0.8.6 binding in a virtual environment, then:

```bash
cd evidence/b01_v5
python proof.py --output-prefix ci_proof_
python verify_reproduction.py --prefix ci_proof_
python escrow_proof.py
python uniqueness_proof.py
cd stress
python stress_generator.py
python stress_runner.py --fresh --run-id direct-cold --timeout-seconds 25
python stress_runner.py --report-only
```

The verifier compares all 53 semantic results, every exact formula and every text
hash with the recorded artifacts. Timings and platform details are expected to
change. A local wall-clock timeout is not a Tau verdict.

## Check the settlement artifacts

The saved-result checks do not rerun the native probe:

```bash
python -m pip install pytest py-ecc
python -m pytest -p no:asyncio evidence/b01_v5/settlement_prototype/test_settlement_prototype.py -q
```

Expected result: 8 passed. The full native probe and the independent follower
probe are Windows-recorded real-node runs; their scripts, adaptations, commands,
raw results and nonclaims are in their own reports.

## Raw artifacts

- `proof_results.json`, `proof_checks.jsonl`, `proof_evidence.md`
- `worker_final.json`
- `node_split_final.json`, `node_allowance_final.json`, `node_rent_final.json`, `node_royalty_final.json`
- `host_model_results.json`, `host_model_run.txt`

The original `proof.py` SHA-256 is
`8c40cced2e94bf0eb441476b99df508a3bfc9f1300bf0c444f0c6874ee1f6bde`.
