# B01 v5 settlement prototype

Date: 2026-12-16

Base recorded in the raw result: `920e551cef6c77c93dd8d82570259a3bf7df28bf`.

Native Python binding: `tau-nanobind 0.8.6`.

## What this is

This is a small local settlement prototype. It runs real signed transactions, real `sendtx`, real `createblock`, real `WorkerSession` outputs, real balance changes, and independent `process_new_block` replay for two scenarios.

It tests:

- split outputs;
- a holding with its own principal;
- allowance draws;
- terminal returns for two different payers;
- rollback of an invalid arrival route;
- rollback of a parent and created step when the created terminal fields are invalid.

This is not the B01 host implementation. The hooks and missing parts are listed below. No result here proves installation, deterministic metering, RPC, durable payment metadata, reorg handling, queue limits, or complete B01 settlement.

## Files

- `settlement_probe.py`: the probe, local hooks, scenarios, and independent followers.
- `settlement_results.json`: raw Tau output maps, signed blocks, state, events, timing, and follower results.
- `test_settlement_prototype.py`: checks the saved result. It can also rerun the native probe.
- `settlement_report.md`: this report.

Probe source SHA-256:

```text
793692e167b3b971e374ff79b8ea6f1f4295eff0e77e472e2697eed35168ea4b
```

The probe loads `split_body()` and `allowance_body()` directly from `../proof.py`. It does not keep a second edited copy of those texts.

`proof.py` SHA-256:

```text
8c40cced2e94bf0eb441476b99df508a3bfc9f1300bf0c444f0c6874ee1f6bde
```

## Real node path

Each scenario starts a new child process with a new SQLite database. A generated test genesis funds the fixed test accounts. The probe signs each transaction with the test account's BLS key.

A signed `sendtx` enters the normal transaction decoder, signature check, sequence check, mempool, and block builder. `createblock` runs main's real consensus apply path. The probe records the block, transaction ids, state root, diagnostic events, balances, holdings, sequences, and fees.

For split and composition, a second Python process then starts a new node and new SQLite database. It receives the serialized blocks and the same disclosed static rule fixture. It does not receive the proposer's lifecycle commit result, holding metadata, hook state, or worker outputs. Its `process_new_block` calls run the workers again and rebuild the payment state.

The two follower checks compare:

- canonical head hash and height;
- main state root;
- ordinary and synthetic holding balances;
- sequence numbers;
- holdings and their fields;
- worker, refusal, and terminal diagnostic events.

The probe also wraps the commit-artifact registry. Every follower claim recorded `present: false`. This checks that the follower did not consume a proposer commit artifact.

Split and composition passed these checks. Restart, snapshot restoration, and fork switching were not tested. The fixture is still static and out of band, so this is not block-only rule installation or discovery.

## Disclosed hooks

Main has no B01 settlement hook. The prototype adds narrow local hooks. They are evidence code, not proposed production integration.

### Output bridge and static fixture

`WorkerSession` returns real Tau output assignments. Main has no B01 rule-output transaction result path that accepts them.

The probe temporarily wraps `TauConsensusEngine.apply`. Before main applies the ordinary signed transaction, the hook recognizes the test transfer or test holding request. It evaluates the applicable fixture in a real worker and decodes the outputs. If the plan is valid and main accepts the signed transaction, the hook applies the settlement changes to main's balance overlay and lifecycle copy.

The rule books are seeded out of band by `scenario_rules()`. The signed transaction does not carry or install the rule text. The hook supports at most one signed transaction per block. Worker preflight before main's ordinary apply is probe ordering, not final production hook ordering.

### Lifecycle metadata and principal

Main's balances are integers. They cannot store a holding's payer, text, registers, wake, history, lineage, or terminal state.

The probe keeps a small holding record on copies of main's lifecycle objects. Holding principal is a synthetic account in main's real balance overlay. Its id is derived from the parent transaction id and output-leg index.

The proposer and independent follower both rebuild this metadata from the transaction, static fixture, and Tau outputs. This checks deterministic reconstruction for the tested blocks. It does not provide a durable B01 payment schema, snapshot format, payment-state root, or restart recovery. Main's recorded state root does not commit this prototype metadata.

### Due sweep and empty-block wake

Main already has `_release_due_retractables` and the empty-block due gate. The probe wraps those two points so a due holding can use the same sweep position.

No new signed wake transaction is used. No fee is charged for the automatic terminal return. The probe asserts that the worker count does not increase during the tested terminal sweeps.

### Windows worker transport

Main's local worker result channel uses an inherited file descriptor. That transport does not work in this Windows environment. The probe adds a local loopback socket adaptation for the worker result channel.

This changes transport only. It does not replace the worker, Tau evaluation, output parser, or native engine.

## Scenario 1: network-started split

The customer sends a signed ordinary transfer of `100` to Alice's arrival-rule account. The fixture is `split_body()` in mode 0. Its pay branch has these three legs:

```text
leg 0: amount 20, recipient i222, kind pay
leg 1: amount 30, recipient i223, kind pay
leg 2: amount 50, recipient i224, kind pay
```

The static slot configuration maps those parties to test accounts A, B, and C. The real worker returned `20`, `30`, and `50` in outputs `o200`, `o204`, and `o208`.

Result:

```text
customer: 100000 -> 99890
A:              0 -> 20
B:              0 -> 30
C:              0 -> 50
miner:          0 -> 10
```

The signed transfer is `100`. The three outputs total `100`. One fee of `10` is charged.

The independent follower accepted the block and matched all checked state and events.

## Scenario 2: composition

The customer sends a signed ordinary transfer of `1000` to Alice. The split fixture creates one holding of `200`. Alice keeps `800` as ordinary credit after the arrival.

The created step runs the real `allowance_body()` worker. It writes no payment legs. It records the terminal time and Alice as terminal recipient. The holding starts with principal `200` and an actual synthetic-account balance of `200`.

Alice then submits three signed holding requests, each asking for `50`. Each request runs the real allowance worker separately. The request output has one pay leg of `50` to Alice. The recorded register outputs are:

```text
request 1: o224 = 50, o226 = 1, principal 200 -> 150
request 2: o224 = 50, o226 = 2, principal 150 -> 100
request 3: o224 = 50, o226 = 3, principal 100 -> 50
```

After the third draw, Alice has `920`: the original `800` free credit plus three draws of `40` after each request's `10` fee. The miner has `40`, including the arrival fee and three request fees.

At the recorded terminal time, an empty due block returns the remaining `50` to Alice. This terminal return runs no Tau step, uses no signature, and charges no fee. The holding closes.

Final result:

```text
customer: 100000 -> 98990
Alice:        0 -> 970
miner:        0 -> 40
```

The raw result contains five worker output maps: arrival, created, and three requests. It also contains every signed block, holding snapshot, and diagnostic event. The terminal event has amount `50` and fee `0`.

The independent follower accepted all five blocks and matched the final state, holdings, roots, sequences, and events. It did not use a proposer commit artifact.

## Scenario 3: two payers, separate terminal returns

Customer 1 and customer 2 each send `1000`. Each arrival gives Alice `800` of ordinary credit and creates a separate holding of `200`.

The two holdings have different parent transaction ids and holding ids. Their terminal recipients are their respective payers, not one shared refund account. At the due sweep, each holding returns its own `200` without another worker execution.

Final result:

```text
customer 1: 100000 -> 99190
customer 2: 100000 -> 99190
Alice:          0 -> 1600
miner:          0 -> 20
```

Each customer's `800` ordinary payment and `10` fee remain spent. Each customer's `200` holding principal comes back. Both holding accounts end empty and the final holding map is empty.

The two terminal events have different recipients and amount `200`. This checks that terminal returns do not use one fixed refund account or mix the two payers' principal.

## Scenario 4: invalid arrival self-route

The arrival fixture tries to make a pay leg back to Alice, the receiving arrival-rule account. The hook refuses it with:

```text
arrival pay leg returns to receiving account
```

Result:

```text
customer: 100000 -> 100000
Alice:          0 -> 0
miner:          0 -> 0
customer sequence: 0
final holdings: none
block transaction ids: none
```

The raw diagnostic events retain the worker output and refusal reason. No signed transaction, balance change, holding, sequence use, or fee is committed.

## Scenario 5: invalid created terminal fields

The created-step fixture produces invalid terminal fields for this test configuration. The hook refuses the created step with:

```text
created step has invalid terminal fields
```

The whole parent arrival and created plan is rolled back.

Result:

```text
customer: 100000 -> 100000
Alice:          0 -> 0
miner:          0 -> 0
customer sequence: 0
final holdings: none
block transaction ids: none
```

The raw diagnostic events are `arrival`, `created`, then `refusal`. No signed transaction, parent output, holding, sequence use, or fee survives. This is a created-step validation and rollback test. It is not a test of every invalid terminal-wrap shape.

## Checks and timing

The full native run passed all five scenarios and both independent followers. The top-level raw fields are:

```text
status: passed
elapsed_s: 641.8735951999843
```

Every scenario has `passed: true`. Every proposer and follower records `native_binding_version: 0.8.6` and `windows_loopback_worker_transport: true`.

The final artifact test run was:

```text
8 passed, 3 warnings in 1.03s
```

The warnings are pytest configuration warnings for unavailable asyncio options because the plugin is disabled. They are not test failures.

## Reproduce

These are the Windows paths used for this local run. Use the repository root as the working directory:

```powershell
$Python = "C:\Users\pc\AppData\Local\Python\bin\python.exe"
$env:PYTHONPATH = "C:\Users\pc\Desktop\bounty\b01_v5\.venv\Lib\site-packages"
& $Python evidence\b01_v5\settlement_prototype\settlement_probe.py
& $Python -m pytest -p no:asyncio evidence\b01_v5\settlement_prototype\test_settlement_prototype.py -q
```

The first command rewrites `settlement_results.json`. It took about ten minutes here. The second command checks the saved raw result without starting Tau.

To rerun the native integration through pytest instead:

```powershell
$Python = "C:\Users\pc\AppData\Local\Python\bin\python.exe"
$env:PYTHONPATH = "C:\Users\pc\Desktop\bounty\b01_v5\.venv\Lib\site-packages"
$env:B01_RERUN_SETTLEMENT = "1"
& $Python -m pytest -p no:asyncio evidence\b01_v5\settlement_prototype\test_settlement_prototype.py -q
```

Verify the probe hash:

```powershell
(Get-FileHash evidence\b01_v5\settlement_prototype\settlement_probe.py -Algorithm SHA256).Hash.ToLower()
```

## Limits and nonclaims

- The output bridge, lifecycle metadata, and due-sweep hooks are local probe code. They are not integrated into main's production consensus interface.
- Only one hooked signed transaction is allowed in a block. The probe does not implement block work reservation, queue limits, or deferred-work handling.
- The rule texts are static out-of-band fixtures. There is no install transaction, install uniqueness check, shape screen, or versioned capability screen.
- Worker preflight runs before main's ordinary signed apply. Final production hook ordering is not implemented.
- There is no deterministic Tau meter. Worker build times and total elapsed time are wall-clock measurements only.
- The prototype does not call the current main `o5` guard for settlement. The tested generic terminal return calls neither Tau nor `o5`.
- Holding requests use local operation keys understood by the hook. Main has no new public B01 transaction schema or RPC here.
- Holding metadata is rebuilt in memory. There is no durable B01 table, payment-state root, snapshot payload, or restart test.
- Split and composition have independent new-process replay with the same static fixture. Two-payer and both negative cases were checked on the proposer only.
- No reorg, conflicting fork, duplicate block, tampered follower block, or persistent restart test was run.
- The allowance test covers one created holding and three draws. It does not prove every allowance, rent, royalty, refund, time, queue, or combined-rules case.
- No real `o5` tightening, owner update, removal, reinstallation, governance reservation, history pagination, or retention behavior is implemented.
- No code from this directory is claimed as production-ready or as a merged B01 stage.

The evidence claim is limited to this: the disclosed local hooks drive the tested settlement operations through real signed blocks and real Tau outputs. An independent block-processing follower reproduces split and composition from the serialized blocks and the same static fixture, without proposer commit artifacts.
