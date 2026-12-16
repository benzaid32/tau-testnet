# Bounty 01 v5 evidence B: node paths and exact check inputs

## Public reproduction run

The [public CI run](https://github.com/benzaid32/tau-b01-ci/actions/runs/49904892867) passed all four jobs on mirror commit `cd7ecd00c1625f760821ca1d40bf776bfb1c41cc`. Host-model and settlement-artifact jobs passed on Ubuntu and Windows. The native-proof job passed on Linux with the official Tau 0.8.6 wheel pinned by SHA-256.

Fresh CI results: the original proof has 53 expected results and 0 unexpected in 146.289294s. Escrow has 12 checks and 0 unexpected in 29.861701s. Output uniqueness has 3 checks and 0 unexpected in 1.672488s. The clean stress run has 85 fresh calls: 83 completed with 74 T and 9 expected F, and 2 timeouts have no semantic verdict. There are 0 mismatches.

The run validates the recorded settlement artifacts with 8 tests but does not rerun its five native scenarios. It does not rerun the independent follower probe or the supplemental universal royalty query. Those remain separately recorded local Windows evidence. CI artifacts are attached to the run.

## WorkerSession path

These runs use the real node `WorkerSession`, not direct `tau.valid` calls. The script asserts the expected payment outputs before recording a step. Cold build includes worker spawn and the native build. Warm steps exclude the first step. The four event types are arrival, request, automatic and created. Split alternates its 20/30/50 mode and its 200-hold mode.

Scripts and raw artifacts are public on the [B01 v5 evidence branch](https://github.com/benzaid32/tau-testnet/tree/bounty-01-v5-evidence/evidence/b01_v5). This is not a code PR.

- split: cold build 1.885679s. First step 0.021729s. Warm median 0.017495s. Warm p95 0.020053s. Warm max 0.020053s. Steps 17.
- allowance: cold build 6.483851s. First step 0.047545s. Warm median 0.068284s. Warm p95 0.140691s. Warm max 0.140691s. Steps 17.
- rent: cold build 3.598277s. First step 0.031921s. Warm median 0.031882s. Warm p95 0.040076s. Warm max 0.040076s. Steps 17.
- royalty: cold build 0.432183s. First step 0.013119s. Warm median 0.011782s. Warm p95 0.013238s. Warm max 0.013238s. Steps 17.

## Real sendtx and createblock probe

Main is `920e551cef6c77c93dd8d82570259a3bf7df28bf`. The probe installs each exact rule through the existing op-0 path, checks that its outputs are in the committed application specification, then sends ordinary signed transfers with the B01 input map. It captures all payment outputs from the real worker during block creation.

This measures the real native worker, transaction admission, proposal, commit and database path. It does not implement B01 leg settlement, the new install RPC, automatic sweeps or record roots. `createblock` reuses the proposal artifact as main does; this is not a separate follower timing. Those are post-approval gates.

Only for this probe, local shared-rule limits are occurrences 100, total nodes 100,000, rule nodes 8,192, depth 128, rule bytes 262,144 and width 384. Custom input streams are 64. The proposed B01 registry has its own limits and does not use these op-0 limits.

Main's op-0 shape parser has no numeric cast or `min` syntax. Where the exact text needs one, this probe supplies its shape directly. It does this only for that exact text. All other admission and apply screens remain. Each result below says whether this exception was used. B01 must implement its own bounded install screen.

- split: install admission 2.130232s. Install block 2.473153s. Transfer admission median 0.009538s. Block median 2.547436s. Block p95 2.723076s. Block max 2.723076s. Blocks 8. Exact-text shape exception: false.
- allowance: install admission 8.074027s. Install block 11.996470s. Transfer admission median 0.009724s. Block median 8.456546s. Block p95 8.593603s. Block max 8.593603s. Blocks 8. Exact-text shape exception: false.
- rent: install admission 4.798660s. Install block 5.257366s. Transfer admission median 0.009800s. Block median 5.016178s. Block p95 5.125016s. Block max 5.125016s. Blocks 8. Exact-text shape exception: true.
- royalty: install admission 0.676095s. Install block 0.980268s. Transfer admission median 0.009691s. Block median 0.878401s. Block p95 0.897950s. Block max 0.897950s. Blocks 8. Exact-text shape exception: true.

Every reported transfer block has at least one captured payment-output call. The output keys include all 23 B01 outputs. Raw JSON files are `worker_final.json` and `node_<text>_final.json` beside the measurement scripts. The full-node implementation PR will add these scripts and raw CI logs.

## Timeout behavior on main

The targeted native tests on main pass: `test_worker_budgets_native.py` and `test_step_refused_recheck_native.py`, 3 passed. They cover local mining deferral on a 0.001-second timeout and retry after a refused engine step. They do not add a payment-block vote.

## Host accounting and commitment model

This is executable Python model evidence. It is not Tau evaluation, main's real `o5` engine or B01 node integration. It does not implement the deterministic meter. The model checks host transitions around legs already chosen by a rule.

`host_model_proof.py` runs 38 tests: 0 failures, 0 errors and 0 skipped. It covers atomic pay and hold legs, fees outside spend caps, cap and cooldown exactly-once accounting, update and remove/reinstall lineage, created-lineage rollback, actual-delta records, state roots and payee Merkle proofs.

The lineage cases cover a paid month followed by new-text update and remove/reinstall, preservation of standing registers and wake, no second created initialization, and rollback to the exact parent root. The record cases cover a draw to someone other than the holding owner, unique record ids, value conservation and tampered payee proofs.

The fixed-width encoding tests construct a dense 256-leaf block. They assert 406 bytes per leaf, 103,936 payload bytes, eight 32-byte siblings per full-block proof, duplicate-key refusal and tamper detection. This is an encoding model, not a measured node database.

One deterministic property test covers 10,000 gross, basis-point and fee combinations. Every split conserves value and every canonical actual-delta record sums to zero. This is Python host arithmetic, not a replacement for the native Tau royalty checks.

The files are `scheduler_model.py`, `policy_model.py`, `payment_commitments.py`, `record_encoding.py` and `host_model_proof.py`. Their SHA-256 values are:

- `scheduler_model.py`: `77e4abb103019e22cf2913e0144ad7d664b133a1fa39657eb94e69f6ad0fbe61`
- `policy_model.py`: `981edc2a4c92e725a166fb6f06551cfec04b17e2b754cca4c816624659f47da4`
- `payment_commitments.py`: `cfbb15b879aaa3ee1377e41e6b7a40a770140d7f83c044016cab6b731d39f1a2`
- `record_encoding.py`: `aaab2b61076e0e292b97947ef24354d2a534cb07873396792443536297bdb4b5`
- `host_model_proof.py`: `1d8087cdb3c155fe9d6de9aa5e4cccc1422045283c8c740503d8c06efdd38929`

## Supplemental native royalty rounding

These four new direct Tau 0.8.6 checks ran on Windows-11-10.0.26200-SP0 with tau-nanobind 0.8.6. They are separate from the original 53-check Linux package. They do not change its texts, script hash or timings. Total new engine time: 5980.131734s.

- royalty universal floor quotient bounds. Expected T, got T. 5978.533794s.
- royalty maximum gross and 9999bp exact. Expected T, got T. 0.542543s.
- royalty one unit gross has zero share and no leg. Expected T, got T. 0.515087s.
- royalty floor off-by-one control. Expected F, got F. 0.540310s.

The universal check proves the quotient lower and upper bounds, not only `share <= gross`. The exact maximum case is gross 16,777,215 at 9,999 basis points: share 16,775,537 and remainder 1,678. The one-unit case has no leg. The off-by-one control is expected F.

`rounding_proof.py` SHA-256: `a73f3d1f5d3269f7bee3734802a17426cea8a9905444f2f8396823a11247c497`. Exact formulas and reports are in `rounding_results.json`. This remains direct native evidence, not host settlement or meter evidence.

## Native two-of-three work escrow

This is an original fifth Tau text for #63. It ran on Windows-11-10.0.26200-SP0 with tau-nanobind 0.8.6. The exact text is 16932 characters with SHA-256 `f0466c51490a9ed5f75b4019421b511a10a6e65464129ab51ed076c26eaf3bbd`. 12 direct native checks took 180.891015s together.

Parties 0, 1 and 2 are reviewers. Party 3 is the worker. The first distinct reviewer records one bit. The second distinct reviewer closes the holding with four legs: worker pay, defect pay, warranty hold and remainder to the owner. The paid marker and holding close stop another settlement. A duplicate reviewer, wrong signer or short balance cannot pay.

- escrow realizable. Expected T, got T. 23.289618s.
- escrow canonical legs. Expected T, got T. 37.511132s.
- escrow created sets terminal and no legs. Expected T, got T. 8.742572s.
- escrow first reviewer records one bit. Expected T, got T. 6.858882s.
- escrow aliased reviewers cannot approve. Expected T, got T. 8.440158s.
- escrow duplicate reviewer cannot settle. Expected T, got T. 9.274654s.
- escrow second distinct reviewer pays four atomic legs. Expected T, got T. 8.466963s.
- escrow short balance records no second approval or payment. Expected T, got T. 10.352601s.
- escrow wrong signer preserves state. Expected T, got T. 7.467119s.
- escrow paid marker blocks another settlement. Expected T, got T. 7.196272s.
- escrow payout never exceeds source. Expected T, got T. 45.418604s.
- escrow wrong worker amount control. Expected F, got F. 7.872440s.

`escrow_proof.py` SHA-256: `757e181811942ae254ab9a504bf5e16089404a6056fce17b722f1e8ff961f34c`. The exact text is in `escrow_text.md`; formulas and reports are in `escrow_results.json`. This is direct native rule evidence. It is not a claim that escrow host settlement is already integrated.

## Native output-uniqueness construction

The installer duplicates the rule with fresh proof-only output names and the same inputs, then requires all 23 output pairs to be equal. This is a mandatory install query in the design, not an assumption from `realizable` or from writing every output.

- split has one unique 23-output packet. Expected T, got T. 7.612247s.
- ambiguous output control is realizable. Expected T, got T. 0.700058s.
- ambiguous output control fails uniqueness. Expected F, got F. 1.979571s.

Total: 10.291876s on Tau 0.8.6. `uniqueness_proof.py` SHA-256: `60f37791e6053207ff6788f3c26f85f2892490809d67381c77e2c49946b0d5d0`. The exact split text passes. The realizable ambiguous control fails uniqueness as expected. Formulas and reports are in `uniqueness_results.json`. This proves the construction and one reference text; every other installation still needs its own query.

## Original adversarial Tau corpus

The corpus has 16 original texts and 69 validity queries. It covers arithmetic-heavy expressions, DNF guards, deep nesting, four-leg fan-out, a 12-query case and reference-text mutations. No competitor text was copied.

Of 85 fresh-process calls, 75 completed: 66 T and 9 expected-F controls, with 0 mismatches. Ten crossed the 25-second local censor and have no semantic verdict. The slowest completed call was `allowance_mut_biweekly` / `canonical` at 21.906849s. Direct isolated-operation wall time summed to 618.731s.

Six exact operations also ran three times in one process. Their results stayed unchanged while timings varied. These are cache-history observations only; the binding internals were not audited and no cache cause is claimed. `tref_count()` is recorded as an observation, not as a work meter.

Six WorkerSession spawn attempts failed before evaluation on main's existing Windows `pass_fds` assertion. This corpus therefore adds no worker cold/warm timing. It does not prove bounded seconds, a deterministic meter or cross-platform equivalence. The full per-call table, exact commands, formulas, hashes and timeout labels are in `stress/stress_report.md` and `stress/stress_results.jsonl`.

## Exact valid-check inputs

For each row, R is the exact text in evidence A. H is the hypothesis and C is the conclusion. The proof script passes `always ((R) -> ((H) -> (C)))` to native `tau.valid`. Empty H or C is shown as `0`. Repeated H and C values have one definition below the table. Expected F rows are controls and must be F.

The `proof.py` SHA-256 is `8c40cced2e94bf0eb441476b99df508a3bfc9f1300bf0c444f0c6874ee1f6bde`. The generator asserts that every displayed H and C pair is the exact pair in the recorded formula before writing this comment.

### split

- split mode 0 exact 20/30/50 legs in one evaluation. Expected T, got T. 0.206782s. H1, C1.
- split total equals source. Expected T, got T. 0.185583s. H1, C2.
- split duplicate recipients still conserve 100. Expected T, got T. 0.190370s. H2, C3.
- split mode 1 exact kind2 allowance holding leg. Expected T, got T. 0.194008s. H3, C4.
- split mode 1 total 200 <= 1000 and net 800. Expected T, got T. 0.194693s. H3, C5.
- split other amounts events and modes have no legs. Expected T, got T. 0.327673s. H4, C6.
- split canonical legs. Expected T, got T. 0.429605s. H5, C7.
- split terminal outputs always zero. Expected T, got T. 0.302802s. H5, C8.
- split false total control. Expected F, got F. 0.206776s. H1, C9.
- split false refusal control. Expected F, got F. 0.181648s. H1, C10.

H1:

```tau
(i200[t]:bv[16] = { 1 }:bv[16]) && (i201[t]:bv[24] = { 100 }:bv[24]) && (i211[t]:bv[8] = { 0 }:bv[8])
```

H2:

```tau
(i200[t]:bv[16] = { 1 }:bv[16]) && (i201[t]:bv[24] = { 100 }:bv[24]) && (i211[t]:bv[8] = { 0 }:bv[8]) && (i222[t]:bv[384] = i223[t]:bv[384]) && (i223[t]:bv[384] = i224[t]:bv[384])
```

H3:

```tau
(i200[t]:bv[16] = { 1 }:bv[16]) && (i201[t]:bv[24] = { 1000 }:bv[24]) && (i211[t]:bv[8] = { 1 }:bv[8]) && ((i210[t]:bv[16] >= { 1 }:bv[16]) && (i210[t]:bv[16] <= { 15 }:bv[16]))
```

H4:

```tau
!((i200[t]:bv[16] = { 1 }:bv[16]) && (i201[t]:bv[24] = { 100 }:bv[24]) && (i211[t]:bv[8] = { 0 }:bv[8])) && !((i200[t]:bv[16] = { 1 }:bv[16]) && (i201[t]:bv[24] = { 1000 }:bv[24]) && (i211[t]:bv[8] = { 1 }:bv[8]) && ((i210[t]:bv[16] >= { 1 }:bv[16]) && (i210[t]:bv[16] <= { 15 }:bv[16])))
```

H5:

```tau
({ 1 }:bv[8] = { 1 }:bv[8])
```

C1:

```tau
(o200[t]:bv[24] = { 20 }:bv[24]) && (o201[t]:bv[384] = i222[t]:bv[384]) && (o202[t]:bv[8] = { 1 }:bv[8]) && (o203[t]:bv[16] = { 0 }:bv[16]) && (o204[t]:bv[24] = { 30 }:bv[24]) && (o205[t]:bv[384] = i223[t]:bv[384]) && (o206[t]:bv[8] = { 1 }:bv[8]) && (o207[t]:bv[16] = { 0 }:bv[16]) && (o208[t]:bv[24] = { 50 }:bv[24]) && (o209[t]:bv[384] = i224[t]:bv[384]) && (o210[t]:bv[8] = { 1 }:bv[8]) && (o211[t]:bv[16] = { 0 }:bv[16]) && (o212[t]:bv[24] = { 0 }:bv[24]) && (o213[t]:bv[384] = { 0 }:bv[384]) && (o214[t]:bv[8] = { 0 }:bv[8]) && (o215[t]:bv[16] = { 0 }:bv[16])
```

C2:

```tau
((bv[26]) o200[t]:bv[24] + (bv[26]) o204[t]:bv[24] + (bv[26]) o208[t]:bv[24] + (bv[26]) o212[t]:bv[24]) = (bv[26]) i201[t]:bv[24]
```

C3:

```tau
((bv[26]) o200[t]:bv[24] + (bv[26]) o204[t]:bv[24] + (bv[26]) o208[t]:bv[24] + (bv[26]) o212[t]:bv[24] = { 100 }:bv[26]) && (o200[t]:bv[24] = { 20 }:bv[24]) && (o204[t]:bv[24] = { 30 }:bv[24]) && (o208[t]:bv[24] = { 50 }:bv[24])
```

C4:

```tau
(o200[t]:bv[24] = { 200 }:bv[24]) && (o201[t]:bv[384] = i222[t]:bv[384]) && (o202[t]:bv[8] = { 2 }:bv[8]) && (o203[t]:bv[16] = i210[t]:bv[16]) && (o206[t]:bv[8] = { 0 }:bv[8]) && (o210[t]:bv[8] = { 0 }:bv[8]) && (o214[t]:bv[8] = { 0 }:bv[8])
```

C5:

```tau
((bv[26]) o200[t]:bv[24] + (bv[26]) o204[t]:bv[24] + (bv[26]) o208[t]:bv[24] + (bv[26]) o212[t]:bv[24] = { 200 }:bv[26]) && ((bv[26]) i201[t]:bv[24] - ((bv[26]) o200[t]:bv[24] + (bv[26]) o204[t]:bv[24] + (bv[26]) o208[t]:bv[24] + (bv[26]) o212[t]:bv[24]) = { 800 }:bv[26])
```

C6:

```tau
(o202[t]:bv[8] = { 0 }:bv[8]) && (o206[t]:bv[8] = { 0 }:bv[8]) && (o210[t]:bv[8] = { 0 }:bv[8]) && (o214[t]:bv[8] = { 0 }:bv[8]) && (o232[t]:bv[8] = { 0 }:bv[8]) && (o234[t]:bv[8] = { 0 }:bv[8])
```

C7:

```tau
((o202[t]:bv[8] = { 0 }:bv[8]) -> ((o200[t]:bv[24] = { 0 }:bv[24]) && (o201[t]:bv[384] = { 0 }:bv[384]) && (o203[t]:bv[16] = { 0 }:bv[16]))) && ((o202[t]:bv[8] = { 1 }:bv[8]) -> ((o200[t]:bv[24] > { 0 }:bv[24]) && (o203[t]:bv[16] = { 0 }:bv[16]))) && ((o202[t]:bv[8] = { 2 }:bv[8]) -> ((o200[t]:bv[24] > { 0 }:bv[24]) && (o203[t]:bv[16] >= { 1 }:bv[16]) && (o203[t]:bv[16] <= { 15 }:bv[16]))) && (o202[t]:bv[8] <= { 2 }:bv[8]) && ((o206[t]:bv[8] = { 0 }:bv[8]) -> ((o204[t]:bv[24] = { 0 }:bv[24]) && (o205[t]:bv[384] = { 0 }:bv[384]) && (o207[t]:bv[16] = { 0 }:bv[16]))) && ((o206[t]:bv[8] = { 1 }:bv[8]) -> ((o204[t]:bv[24] > { 0 }:bv[24]) && (o207[t]:bv[16] = { 0 }:bv[16]))) && ((o206[t]:bv[8] = { 2 }:bv[8]) -> ((o204[t]:bv[24] > { 0 }:bv[24]) && (o207[t]:bv[16] >= { 1 }:bv[16]) && (o207[t]:bv[16] <= { 15 }:bv[16]))) && (o206[t]:bv[8] <= { 2 }:bv[8]) && ((o210[t]:bv[8] = { 0 }:bv[8]) -> ((o208[t]:bv[24] = { 0 }:bv[24]) && (o209[t]:bv[384] = { 0 }:bv[384]) && (o211[t]:bv[16] = { 0 }:bv[16]))) && ((o210[t]:bv[8] = { 1 }:bv[8]) -> ((o208[t]:bv[24] > { 0 }:bv[24]) && (o211[t]:bv[16] = { 0 }:bv[16]))) && ((o210[t]:bv[8] = { 2 }:bv[8]) -> ((o208[t]:bv[24] > { 0 }:bv[24]) && (o211[t]:bv[16] >= { 1 }:bv[16]) && (o211[t]:bv[16] <= { 15 }:bv[16]))) && (o210[t]:bv[8] <= { 2 }:bv[8]) && ((o214[t]:bv[8] = { 0 }:bv[8]) -> ((o212[t]:bv[24] = { 0 }:bv[24]) && (o213[t]:bv[384] = { 0 }:bv[384]) && (o215[t]:bv[16] = { 0 }:bv[16]))) && ((o214[t]:bv[8] = { 1 }:bv[8]) -> ((o212[t]:bv[24] > { 0 }:bv[24]) && (o215[t]:bv[16] = { 0 }:bv[16]))) && ((o214[t]:bv[8] = { 2 }:bv[8]) -> ((o212[t]:bv[24] > { 0 }:bv[24]) && (o215[t]:bv[16] >= { 1 }:bv[16]) && (o215[t]:bv[16] <= { 15 }:bv[16]))) && (o214[t]:bv[8] <= { 2 }:bv[8])
```

C8:

```tau
(o236[t]:bv[64] = { 0 }:bv[64]) && (o238[t]:bv[384] = { 0 }:bv[384])
```

C9:

```tau
((bv[26]) o200[t]:bv[24] + (bv[26]) o204[t]:bv[24] + (bv[26]) o208[t]:bv[24] + (bv[26]) o212[t]:bv[24]) != { 100 }:bv[26]
```

C10:

```tau
(o234[t]:bv[8] = { 1 }:bv[8])
```

### allowance

- allowance canonical legs. Expected T, got T. 3.190969s. H1, C1.
- allowance terminal outputs zero outside created. Expected T, got T. 2.645463s. H2, C2.
- allowance total never exceeds holding. Expected T, got T. 3.448712s. H1, C3.
- allowance pay <= request. Expected T, got T. 2.813816s. H3, C4.
- allowance pay <= holding. Expected T, got T. 3.214802s. H3, C5.
- allowance same-week cap and counter. Expected T, got T. 3.322143s. H4, C6.
- allowance new-week reset. Expected T, got T. 2.733712s. H5, C7.
- allowance request recipient and immediate kind. Expected T, got T. 2.690802s. H3, C8.
- allowance exact lock boundary pays 40. Expected T, got T. 1.433930s. H6, C9.
- allowance same-week remaining cap pays 20. Expected T, got T. 1.419542s. H7, C10.
- allowance created sets terminal and no ordinary wake. Expected T, got T. 1.482206s. H8, C11.
- allowance created mode 1 terminal recipient is payer. Expected T, got T. 1.274422s. H9, C12.
- allowance created other modes terminal recipient is owner. Expected T, got T. 1.167728s. H10, C13.
- allowance wrong-party draw control. Expected F, got F. 1.297798s. H11, C14.
- allowance early-draw control. Expected F, got F. 1.306573s. H12, C14.
- allowance wrapped-lock overflow control. Expected F, got F. 1.375292s. H13, C14.
- allowance terminal-boundary request control. Expected F, got F. 1.361892s. H14, C14.

H1:

```tau
({ 1 }:bv[8] = { 1 }:bv[8])
```

H2:

```tau
!(i200[t]:bv[16] = { 4 }:bv[16])
```

H3:

```tau
((i200[t]:bv[16] = { 2 }:bv[16]) && (i202[t]:bv[384] = i222[t]:bv[384]) && ((i207[t]:bv[64] + i219[t]:bv[64]) >= i207[t]:bv[64]) && (i5[t]:bv[64] >= (i207[t]:bv[64] + i219[t]:bv[64])) && (i5[t]:bv[64] < i232[t]:bv[64])) && (o200[t]:bv[24] > { 0 }:bv[24])
```

H4:

```tau
(((i200[t]:bv[16] = { 2 }:bv[16]) && (i202[t]:bv[384] = i222[t]:bv[384]) && ((i207[t]:bv[64] + i219[t]:bv[64]) >= i207[t]:bv[64]) && (i5[t]:bv[64] >= (i207[t]:bv[64] + i219[t]:bv[64])) && (i5[t]:bv[64] < i232[t]:bv[64])) && (o200[t]:bv[24] > { 0 }:bv[24])) && (o226[t]:bv[64] = i216[t]:bv[64])
```

H5:

```tau
(((i200[t]:bv[16] = { 2 }:bv[16]) && (i202[t]:bv[384] = i222[t]:bv[384]) && ((i207[t]:bv[64] + i219[t]:bv[64]) >= i207[t]:bv[64]) && (i5[t]:bv[64] >= (i207[t]:bv[64] + i219[t]:bv[64])) && (i5[t]:bv[64] < i232[t]:bv[64])) && (o200[t]:bv[24] > { 0 }:bv[24])) && (o226[t]:bv[64] != i216[t]:bv[64])
```

H6:

```tau
(i200[t]:bv[16] = { 2 }:bv[16]) && (i202[t]:bv[384] = i222[t]:bv[384]) && (i207[t]:bv[64] = { 0 }:bv[64]) && (i219[t]:bv[64] = { 100 }:bv[64]) && (i220[t]:bv[64] = { 1000 }:bv[64]) && (i232[t]:bv[64] = { 1000 }:bv[64]) && (i5[t]:bv[64] = { 100 }:bv[64]) && (i201[t]:bv[24] = { 40 }:bv[24]) && (i218[t]:bv[24] = { 100 }:bv[24]) && (i2[t]:bv[24] = { 500 }:bv[24]) && (i214[t]:bv[24] = { 0 }:bv[24]) && (i216[t]:bv[64] = { 0 }:bv[64])
```

H7:

```tau
(i200[t]:bv[16] = { 2 }:bv[16]) && (i202[t]:bv[384] = i222[t]:bv[384]) && (i207[t]:bv[64] = { 0 }:bv[64]) && (i219[t]:bv[64] = { 0 }:bv[64]) && (i220[t]:bv[64] = { 1000 }:bv[64]) && (i232[t]:bv[64] = { 1000 }:bv[64]) && (i5[t]:bv[64] = { 100 }:bv[64]) && (i201[t]:bv[24] = { 50 }:bv[24]) && (i218[t]:bv[24] = { 100 }:bv[24]) && (i2[t]:bv[24] = { 500 }:bv[24]) && (i214[t]:bv[24] = { 80 }:bv[24]) && (i216[t]:bv[64] = { 0 }:bv[64])
```

H8:

```tau
(i200[t]:bv[16] = { 4 }:bv[16])
```

H9:

```tau
(i200[t]:bv[16] = { 4 }:bv[16]) && (i211[t]:bv[8] = { 1 }:bv[8])
```

H10:

```tau
(i200[t]:bv[16] = { 4 }:bv[16]) && !(i211[t]:bv[8] = { 1 }:bv[8])
```

H11:

```tau
(i200[t]:bv[16] = { 2 }:bv[16]) && !(i202[t]:bv[384] = i222[t]:bv[384])
```

H12:

```tau
(i200[t]:bv[16] = { 2 }:bv[16]) && (i202[t]:bv[384] = i222[t]:bv[384]) && (i5[t]:bv[64] < (i207[t]:bv[64] + i219[t]:bv[64]))
```

H13:

```tau
(i200[t]:bv[16] = { 2 }:bv[16]) && (i202[t]:bv[384] = i222[t]:bv[384]) && ((i207[t]:bv[64] + i219[t]:bv[64]) < i207[t]:bv[64])
```

H14:

```tau
(i200[t]:bv[16] = { 2 }:bv[16]) && (i202[t]:bv[384] = i222[t]:bv[384]) && (i5[t]:bv[64] >= i232[t]:bv[64])
```

C1:

```tau
((o202[t]:bv[8] = { 0 }:bv[8]) -> ((o200[t]:bv[24] = { 0 }:bv[24]) && (o201[t]:bv[384] = { 0 }:bv[384]) && (o203[t]:bv[16] = { 0 }:bv[16]))) && ((o202[t]:bv[8] = { 1 }:bv[8]) -> ((o200[t]:bv[24] > { 0 }:bv[24]) && (o203[t]:bv[16] = { 0 }:bv[16]))) && ((o202[t]:bv[8] = { 2 }:bv[8]) -> ((o200[t]:bv[24] > { 0 }:bv[24]) && (o203[t]:bv[16] >= { 1 }:bv[16]) && (o203[t]:bv[16] <= { 15 }:bv[16]))) && (o202[t]:bv[8] <= { 2 }:bv[8]) && ((o206[t]:bv[8] = { 0 }:bv[8]) -> ((o204[t]:bv[24] = { 0 }:bv[24]) && (o205[t]:bv[384] = { 0 }:bv[384]) && (o207[t]:bv[16] = { 0 }:bv[16]))) && ((o206[t]:bv[8] = { 1 }:bv[8]) -> ((o204[t]:bv[24] > { 0 }:bv[24]) && (o207[t]:bv[16] = { 0 }:bv[16]))) && ((o206[t]:bv[8] = { 2 }:bv[8]) -> ((o204[t]:bv[24] > { 0 }:bv[24]) && (o207[t]:bv[16] >= { 1 }:bv[16]) && (o207[t]:bv[16] <= { 15 }:bv[16]))) && (o206[t]:bv[8] <= { 2 }:bv[8]) && ((o210[t]:bv[8] = { 0 }:bv[8]) -> ((o208[t]:bv[24] = { 0 }:bv[24]) && (o209[t]:bv[384] = { 0 }:bv[384]) && (o211[t]:bv[16] = { 0 }:bv[16]))) && ((o210[t]:bv[8] = { 1 }:bv[8]) -> ((o208[t]:bv[24] > { 0 }:bv[24]) && (o211[t]:bv[16] = { 0 }:bv[16]))) && ((o210[t]:bv[8] = { 2 }:bv[8]) -> ((o208[t]:bv[24] > { 0 }:bv[24]) && (o211[t]:bv[16] >= { 1 }:bv[16]) && (o211[t]:bv[16] <= { 15 }:bv[16]))) && (o210[t]:bv[8] <= { 2 }:bv[8]) && ((o214[t]:bv[8] = { 0 }:bv[8]) -> ((o212[t]:bv[24] = { 0 }:bv[24]) && (o213[t]:bv[384] = { 0 }:bv[384]) && (o215[t]:bv[16] = { 0 }:bv[16]))) && ((o214[t]:bv[8] = { 1 }:bv[8]) -> ((o212[t]:bv[24] > { 0 }:bv[24]) && (o215[t]:bv[16] = { 0 }:bv[16]))) && ((o214[t]:bv[8] = { 2 }:bv[8]) -> ((o212[t]:bv[24] > { 0 }:bv[24]) && (o215[t]:bv[16] >= { 1 }:bv[16]) && (o215[t]:bv[16] <= { 15 }:bv[16]))) && (o214[t]:bv[8] <= { 2 }:bv[8])
```

C2:

```tau
(o236[t]:bv[64] = { 0 }:bv[64]) && (o238[t]:bv[384] = { 0 }:bv[384])
```

C3:

```tau
((bv[26]) o200[t]:bv[24] + (bv[26]) o204[t]:bv[24] + (bv[26]) o208[t]:bv[24] + (bv[26]) o212[t]:bv[24]) <= (bv[26]) i2[t]:bv[24]
```

C4:

```tau
(o200[t]:bv[24] <= i201[t]:bv[24])
```

C5:

```tau
(o200[t]:bv[24] <= i2[t]:bv[24])
```

C6:

```tau
(o224[t]:bv[24] <= i218[t]:bv[24]) && (o224[t]:bv[24] >= i214[t]:bv[24]) && ((o224[t]:bv[24] - i214[t]:bv[24]) = o200[t]:bv[24])
```

C7:

```tau
(o224[t]:bv[24] = o200[t]:bv[24]) && (o224[t]:bv[24] <= i218[t]:bv[24])
```

C8:

```tau
(o202[t]:bv[8] = { 1 }:bv[8]) && (o203[t]:bv[16] = { 0 }:bv[16]) && (o201[t]:bv[384] = i203[t]:bv[384]) && (o206[t]:bv[8] = { 0 }:bv[8]) && (o210[t]:bv[8] = { 0 }:bv[8]) && (o214[t]:bv[8] = { 0 }:bv[8])
```

C9:

```tau
(o202[t]:bv[8] = { 1 }:bv[8]) && (o203[t]:bv[16] = { 0 }:bv[16]) && (o200[t]:bv[24] = { 40 }:bv[24]) && (o201[t]:bv[384] = i203[t]:bv[384]) && (o206[t]:bv[8] = { 0 }:bv[8]) && (o210[t]:bv[8] = { 0 }:bv[8]) && (o214[t]:bv[8] = { 0 }:bv[8]) && (o224[t]:bv[24] = { 40 }:bv[24])
```

C10:

```tau
(o202[t]:bv[8] = { 1 }:bv[8]) && (o203[t]:bv[16] = { 0 }:bv[16]) && (o200[t]:bv[24] = { 20 }:bv[24]) && (o201[t]:bv[384] = i203[t]:bv[384]) && (o206[t]:bv[8] = { 0 }:bv[8]) && (o210[t]:bv[8] = { 0 }:bv[8]) && (o214[t]:bv[8] = { 0 }:bv[8]) && (o224[t]:bv[24] = { 100 }:bv[24])
```

C11:

```tau
(o202[t]:bv[8] = { 0 }:bv[8]) && (o206[t]:bv[8] = { 0 }:bv[8]) && (o210[t]:bv[8] = { 0 }:bv[8]) && (o214[t]:bv[8] = { 0 }:bv[8]) && (o224[t]:bv[24] = { 0 }:bv[24]) && (o226[t]:bv[64] = { 0 }:bv[64]) && (o228[t]:bv[64] = { 0 }:bv[64]) && (o232[t]:bv[8] = { 0 }:bv[8]) && (o234[t]:bv[8] = { 0 }:bv[8]) && (o236[t]:bv[64] = (i207[t]:bv[64] + i220[t]:bv[64]))
```

C12:

```tau
(o238[t]:bv[384] = i206[t]:bv[384])
```

C13:

```tau
(o238[t]:bv[384] = i204[t]:bv[384])
```

C14:

```tau
(o200[t]:bv[24] > { 0 }:bv[24])
```

### rent

- rent canonical legs. Expected T, got T. 2.025633s. H1, C1.
- rent terminal outputs always zero. Expected T, got T. 2.354116s. H1, C2.
- rent created sets month zero and first wake. Expected T, got T. 0.375799s. H2, C3.
- rent valid current-month due pays once and marks month. Expected T, got T. 0.414215s. H3, C4.
- rent next wake clamps anchor to next month length. Expected T, got T. 0.395616s. H4, C5.
- rent first stored wake boundary pays 100. Expected T, got T. 0.425585s. H5, C6.
- rent expired occurrence advances only wake. Expected T, got T. 2.616388s. H6, C7.
- rent Jan31 wake on Feb1 pays zero and does not mark February. Expected T, got T. 0.436419s. H7, C8.
- rent short balance preserves occurrence marker and stored wake. Expected T, got T. 0.386520s. H8, C9.
- rent non-due default preserves marker and stored wake. Expected T, got T. 2.128664s. H9, C9.
- rent total never exceeds source. Expected T, got T. 2.293274s. H1, C10.
- rent short-balance payment control. Expected F, got F. 0.594849s. H8, C11.
- rent zero stored wake payment control. Expected F, got F. 0.434550s. H10, C11.
- rent early stored wake payment control. Expected F, got F. 0.887618s. H11, C11.
- rent repeated-month payment control. Expected F, got F. 0.804779s. H12, C11.

H1:

```tau
({ 1 }:bv[8] = { 1 }:bv[8])
```

H2:

```tau
(i200[t]:bv[16] = { 4 }:bv[16])
```

H3:

```tau
((i200[t]:bv[16] = { 3 }:bv[16]) && (i236[t]:bv[64] != { 0 }:bv[64]) && (i229[t]:bv[64] <= i236[t]:bv[64]) && (i236[t]:bv[64] < i230[t]:bv[64]) && (i5[t]:bv[64] >= i236[t]:bv[64]) && (i216[t]:bv[64] != i226[t]:bv[64])) && (i2[t]:bv[24] >= i218[t]:bv[24]) && (i218[t]:bv[24] > { 0 }:bv[24])
```

H4:

```tau
((i200[t]:bv[16] = { 3 }:bv[16]) && (i236[t]:bv[64] != { 0 }:bv[64]) && (i229[t]:bv[64] <= i236[t]:bv[64]) && (i236[t]:bv[64] < i230[t]:bv[64]) && (i5[t]:bv[64] >= i236[t]:bv[64]) && (i216[t]:bv[64] != i226[t]:bv[64])) && (i2[t]:bv[24] >= i218[t]:bv[24]) && (i218[t]:bv[24] > { 0 }:bv[24]) && (i210[t]:bv[16] = { 31 }:bv[16]) && (i231[t]:bv[8] = { 30 }:bv[8]) && (i230[t]:bv[64] = { 1000000 }:bv[64]) && (i220[t]:bv[64] = { 90000 }:bv[64])
```

H5:

```tau
(i200[t]:bv[16] = { 3 }:bv[16]) && (i236[t]:bv[64] = { 90000 }:bv[64]) && (i5[t]:bv[64] = { 90000 }:bv[64]) && (i229[t]:bv[64] = { 0 }:bv[64]) && (i230[t]:bv[64] = { 200000 }:bv[64]) && (i220[t]:bv[64] = { 90000 }:bv[64]) && (i216[t]:bv[64] = { 0 }:bv[64]) && (i226[t]:bv[64] = { 1 }:bv[64]) && (i2[t]:bv[24] = { 500 }:bv[24]) && (i218[t]:bv[24] = { 100 }:bv[24])
```

H6:

```tau
((i200[t]:bv[16] = { 3 }:bv[16]) && (i236[t]:bv[64] != { 0 }:bv[64]) && (i236[t]:bv[64] < i229[t]:bv[64])) && (i210[t]:bv[16] >= { 1 }:bv[16]) && (i210[t]:bv[16] <= { 31 }:bv[16]) && (i228[t]:bv[8] >= { 1 }:bv[8]) && (i228[t]:bv[8] <= { 31 }:bv[8]) && (i229[t]:bv[64] <= { 1000000000000000 }:bv[64])
```

H7:

```tau
(i200[t]:bv[16] = { 3 }:bv[16]) && (i236[t]:bv[64] = { 913600 }:bv[64]) && (i229[t]:bv[64] = { 1000000 }:bv[64]) && (i230[t]:bv[64] = { 3419200 }:bv[64]) && (i5[t]:bv[64] = { 1000001 }:bv[64]) && (i210[t]:bv[16] = { 31 }:bv[16]) && (i228[t]:bv[8] = { 28 }:bv[8]) && (i220[t]:bv[64] = { 90000 }:bv[64]) && (i216[t]:bv[64] = { 24312 }:bv[64]) && (i226[t]:bv[64] = { 24313 }:bv[64]) && (i2[t]:bv[24] = { 500 }:bv[24]) && (i218[t]:bv[24] = { 100 }:bv[24])
```

H8:

```tau
((i200[t]:bv[16] = { 3 }:bv[16]) && (i236[t]:bv[64] != { 0 }:bv[64]) && (i229[t]:bv[64] <= i236[t]:bv[64]) && (i236[t]:bv[64] < i230[t]:bv[64]) && (i5[t]:bv[64] >= i236[t]:bv[64]) && (i216[t]:bv[64] != i226[t]:bv[64])) && (i2[t]:bv[24] < i218[t]:bv[24])
```

H9:

```tau
!(i200[t]:bv[16] = { 4 }:bv[16]) && !((i200[t]:bv[16] = { 3 }:bv[16]) && (i236[t]:bv[64] != { 0 }:bv[64]) && (i229[t]:bv[64] <= i236[t]:bv[64]) && (i236[t]:bv[64] < i230[t]:bv[64]) && (i5[t]:bv[64] >= i236[t]:bv[64]) && (i216[t]:bv[64] != i226[t]:bv[64])) && !((i200[t]:bv[16] = { 3 }:bv[16]) && (i236[t]:bv[64] != { 0 }:bv[64]) && (i236[t]:bv[64] < i229[t]:bv[64]))
```

H10:

```tau
(i200[t]:bv[16] = { 3 }:bv[16]) && (i236[t]:bv[64] = { 0 }:bv[64]) && (i216[t]:bv[64] != i226[t]:bv[64])
```

H11:

```tau
(i200[t]:bv[16] = { 3 }:bv[16]) && (i236[t]:bv[64] != { 0 }:bv[64]) && (i5[t]:bv[64] < i236[t]:bv[64]) && (i216[t]:bv[64] != i226[t]:bv[64])
```

H12:

```tau
(i200[t]:bv[16] = { 3 }:bv[16]) && (i216[t]:bv[64] = i226[t]:bv[64])
```

C1:

```tau
((o202[t]:bv[8] = { 0 }:bv[8]) -> ((o200[t]:bv[24] = { 0 }:bv[24]) && (o201[t]:bv[384] = { 0 }:bv[384]) && (o203[t]:bv[16] = { 0 }:bv[16]))) && ((o202[t]:bv[8] = { 1 }:bv[8]) -> ((o200[t]:bv[24] > { 0 }:bv[24]) && (o203[t]:bv[16] = { 0 }:bv[16]))) && ((o202[t]:bv[8] = { 2 }:bv[8]) -> ((o200[t]:bv[24] > { 0 }:bv[24]) && (o203[t]:bv[16] >= { 1 }:bv[16]) && (o203[t]:bv[16] <= { 15 }:bv[16]))) && (o202[t]:bv[8] <= { 2 }:bv[8]) && ((o206[t]:bv[8] = { 0 }:bv[8]) -> ((o204[t]:bv[24] = { 0 }:bv[24]) && (o205[t]:bv[384] = { 0 }:bv[384]) && (o207[t]:bv[16] = { 0 }:bv[16]))) && ((o206[t]:bv[8] = { 1 }:bv[8]) -> ((o204[t]:bv[24] > { 0 }:bv[24]) && (o207[t]:bv[16] = { 0 }:bv[16]))) && ((o206[t]:bv[8] = { 2 }:bv[8]) -> ((o204[t]:bv[24] > { 0 }:bv[24]) && (o207[t]:bv[16] >= { 1 }:bv[16]) && (o207[t]:bv[16] <= { 15 }:bv[16]))) && (o206[t]:bv[8] <= { 2 }:bv[8]) && ((o210[t]:bv[8] = { 0 }:bv[8]) -> ((o208[t]:bv[24] = { 0 }:bv[24]) && (o209[t]:bv[384] = { 0 }:bv[384]) && (o211[t]:bv[16] = { 0 }:bv[16]))) && ((o210[t]:bv[8] = { 1 }:bv[8]) -> ((o208[t]:bv[24] > { 0 }:bv[24]) && (o211[t]:bv[16] = { 0 }:bv[16]))) && ((o210[t]:bv[8] = { 2 }:bv[8]) -> ((o208[t]:bv[24] > { 0 }:bv[24]) && (o211[t]:bv[16] >= { 1 }:bv[16]) && (o211[t]:bv[16] <= { 15 }:bv[16]))) && (o210[t]:bv[8] <= { 2 }:bv[8]) && ((o214[t]:bv[8] = { 0 }:bv[8]) -> ((o212[t]:bv[24] = { 0 }:bv[24]) && (o213[t]:bv[384] = { 0 }:bv[384]) && (o215[t]:bv[16] = { 0 }:bv[16]))) && ((o214[t]:bv[8] = { 1 }:bv[8]) -> ((o212[t]:bv[24] > { 0 }:bv[24]) && (o215[t]:bv[16] = { 0 }:bv[16]))) && ((o214[t]:bv[8] = { 2 }:bv[8]) -> ((o212[t]:bv[24] > { 0 }:bv[24]) && (o215[t]:bv[16] >= { 1 }:bv[16]) && (o215[t]:bv[16] <= { 15 }:bv[16]))) && (o214[t]:bv[8] <= { 2 }:bv[8])
```

C2:

```tau
(o236[t]:bv[64] = { 0 }:bv[64]) && (o238[t]:bv[384] = { 0 }:bv[384])
```

C3:

```tau
(o202[t]:bv[8] = { 0 }:bv[8]) && (o206[t]:bv[8] = { 0 }:bv[8]) && (o210[t]:bv[8] = { 0 }:bv[8]) && (o214[t]:bv[8] = { 0 }:bv[8]) && (o226[t]:bv[64] = { 0 }:bv[64]) && (o228[t]:bv[64] = i220[t]:bv[64]) && (o232[t]:bv[8] = { 0 }:bv[8]) && (o234[t]:bv[8] = { 0 }:bv[8])
```

C4:

```tau
(o202[t]:bv[8] = { 1 }:bv[8]) && (o203[t]:bv[16] = { 0 }:bv[16]) && (o200[t]:bv[24] = i218[t]:bv[24]) && (o201[t]:bv[384] = i222[t]:bv[384]) && (o206[t]:bv[8] = { 0 }:bv[8]) && (o210[t]:bv[8] = { 0 }:bv[8]) && (o214[t]:bv[8] = { 0 }:bv[8]) && (o226[t]:bv[64] = i226[t]:bv[64]) && (o228[t]:bv[64] = (i230[t]:bv[64] + (min((bv[64]) i210[t]:bv[16], (bv[64]) i231[t]:bv[8]) - { 1 }:bv[64]) * { 86400 }:bv[64] + (i220[t]:bv[64] % { 86400 }:bv[64]))) && (o232[t]:bv[8] = { 0 }:bv[8])
```

C5:

```tau
(o228[t]:bv[64] = { 3509200 }:bv[64])
```

C6:

```tau
(o202[t]:bv[8] = { 1 }:bv[8]) && (o203[t]:bv[16] = { 0 }:bv[16]) && (o200[t]:bv[24] = { 100 }:bv[24]) && (o201[t]:bv[384] = i222[t]:bv[384]) && (o206[t]:bv[8] = { 0 }:bv[8]) && (o210[t]:bv[8] = { 0 }:bv[8]) && (o214[t]:bv[8] = { 0 }:bv[8])
```

C7:

```tau
(o202[t]:bv[8] = { 0 }:bv[8]) && (o206[t]:bv[8] = { 0 }:bv[8]) && (o210[t]:bv[8] = { 0 }:bv[8]) && (o214[t]:bv[8] = { 0 }:bv[8]) && (o224[t]:bv[24] = i214[t]:bv[24]) && (o226[t]:bv[64] = i216[t]:bv[64]) && (o228[t]:bv[64] = (i229[t]:bv[64] + (min((bv[64]) i210[t]:bv[16], (bv[64]) i228[t]:bv[8]) - { 1 }:bv[64]) * { 86400 }:bv[64] + (i220[t]:bv[64] % { 86400 }:bv[64]))) && (o228[t]:bv[64] > i236[t]:bv[64]) && (o232[t]:bv[8] = { 0 }:bv[8])
```

C8:

```tau
(o202[t]:bv[8] = { 0 }:bv[8]) && (o206[t]:bv[8] = { 0 }:bv[8]) && (o210[t]:bv[8] = { 0 }:bv[8]) && (o214[t]:bv[8] = { 0 }:bv[8]) && (o226[t]:bv[64] = { 24312 }:bv[64]) && (o226[t]:bv[64] != i226[t]:bv[64]) && (o228[t]:bv[64] = (i229[t]:bv[64] + (min((bv[64]) i210[t]:bv[16], (bv[64]) i228[t]:bv[8]) - { 1 }:bv[64]) * { 86400 }:bv[64] + (i220[t]:bv[64] % { 86400 }:bv[64])))
```

C9:

```tau
(o202[t]:bv[8] = { 0 }:bv[8]) && (o206[t]:bv[8] = { 0 }:bv[8]) && (o210[t]:bv[8] = { 0 }:bv[8]) && (o214[t]:bv[8] = { 0 }:bv[8]) && (o224[t]:bv[24] = i214[t]:bv[24]) && (o226[t]:bv[64] = i216[t]:bv[64]) && (o228[t]:bv[64] = i236[t]:bv[64]) && (o232[t]:bv[8] = { 0 }:bv[8])
```

C10:

```tau
((bv[26]) o200[t]:bv[24] + (bv[26]) o204[t]:bv[24] + (bv[26]) o208[t]:bv[24] + (bv[26]) o212[t]:bv[24]) <= (bv[26]) i2[t]:bv[24]
```

C11:

```tau
(o200[t]:bv[24] > { 0 }:bv[24])
```

### royalty

- royalty canonical legs. Expected T, got T. 1.359062s. H1, C1.
- royalty terminal outputs always zero. Expected T, got T. 1.090663s. H1, C2.
- royalty wide-bps amount <= arrival. Expected T, got T. 81.140101s. H2, C3.
- royalty exact 101 at 2000bp routes 20 and net 81. Expected T, got T. 0.217010s. H3, C4.
- royalty zero share has no legs. Expected T, got T. 0.181723s. H4, C5.
- royalty non-arrival has no legs. Expected T, got T. 0.181465s. H5, C6.
- royalty wrong-share control. Expected F, got F. 0.201822s. H3, C7.

H1:

```tau
({ 1 }:bv[8] = { 1 }:bv[8])
```

H2:

```tau
(i200[t]:bv[16] = { 1 }:bv[16]) && (i210[t]:bv[16] <= { 9999 }:bv[16])
```

H3:

```tau
(i200[t]:bv[16] = { 1 }:bv[16]) && (i201[t]:bv[24] = { 101 }:bv[24]) && (i210[t]:bv[16] = { 2000 }:bv[16])
```

H4:

```tau
(i200[t]:bv[16] = { 1 }:bv[16]) && (((bv[38]) i201[t]:bv[24] * (bv[38]) i210[t]:bv[16]) / { 10000 }:bv[38] = { 0 }:bv[38])
```

H5:

```tau
!(i200[t]:bv[16] = { 1 }:bv[16])
```

C1:

```tau
((o202[t]:bv[8] = { 0 }:bv[8]) -> ((o200[t]:bv[24] = { 0 }:bv[24]) && (o201[t]:bv[384] = { 0 }:bv[384]) && (o203[t]:bv[16] = { 0 }:bv[16]))) && ((o202[t]:bv[8] = { 1 }:bv[8]) -> ((o200[t]:bv[24] > { 0 }:bv[24]) && (o203[t]:bv[16] = { 0 }:bv[16]))) && ((o202[t]:bv[8] = { 2 }:bv[8]) -> ((o200[t]:bv[24] > { 0 }:bv[24]) && (o203[t]:bv[16] >= { 1 }:bv[16]) && (o203[t]:bv[16] <= { 15 }:bv[16]))) && (o202[t]:bv[8] <= { 2 }:bv[8]) && ((o206[t]:bv[8] = { 0 }:bv[8]) -> ((o204[t]:bv[24] = { 0 }:bv[24]) && (o205[t]:bv[384] = { 0 }:bv[384]) && (o207[t]:bv[16] = { 0 }:bv[16]))) && ((o206[t]:bv[8] = { 1 }:bv[8]) -> ((o204[t]:bv[24] > { 0 }:bv[24]) && (o207[t]:bv[16] = { 0 }:bv[16]))) && ((o206[t]:bv[8] = { 2 }:bv[8]) -> ((o204[t]:bv[24] > { 0 }:bv[24]) && (o207[t]:bv[16] >= { 1 }:bv[16]) && (o207[t]:bv[16] <= { 15 }:bv[16]))) && (o206[t]:bv[8] <= { 2 }:bv[8]) && ((o210[t]:bv[8] = { 0 }:bv[8]) -> ((o208[t]:bv[24] = { 0 }:bv[24]) && (o209[t]:bv[384] = { 0 }:bv[384]) && (o211[t]:bv[16] = { 0 }:bv[16]))) && ((o210[t]:bv[8] = { 1 }:bv[8]) -> ((o208[t]:bv[24] > { 0 }:bv[24]) && (o211[t]:bv[16] = { 0 }:bv[16]))) && ((o210[t]:bv[8] = { 2 }:bv[8]) -> ((o208[t]:bv[24] > { 0 }:bv[24]) && (o211[t]:bv[16] >= { 1 }:bv[16]) && (o211[t]:bv[16] <= { 15 }:bv[16]))) && (o210[t]:bv[8] <= { 2 }:bv[8]) && ((o214[t]:bv[8] = { 0 }:bv[8]) -> ((o212[t]:bv[24] = { 0 }:bv[24]) && (o213[t]:bv[384] = { 0 }:bv[384]) && (o215[t]:bv[16] = { 0 }:bv[16]))) && ((o214[t]:bv[8] = { 1 }:bv[8]) -> ((o212[t]:bv[24] > { 0 }:bv[24]) && (o215[t]:bv[16] = { 0 }:bv[16]))) && ((o214[t]:bv[8] = { 2 }:bv[8]) -> ((o212[t]:bv[24] > { 0 }:bv[24]) && (o215[t]:bv[16] >= { 1 }:bv[16]) && (o215[t]:bv[16] <= { 15 }:bv[16]))) && (o214[t]:bv[8] <= { 2 }:bv[8])
```

C2:

```tau
(o236[t]:bv[64] = { 0 }:bv[64]) && (o238[t]:bv[384] = { 0 }:bv[384])
```

C3:

```tau
(o200[t]:bv[24] <= i201[t]:bv[24])
```

C4:

```tau
(o202[t]:bv[8] = { 1 }:bv[8]) && (o203[t]:bv[16] = { 0 }:bv[16]) && (o200[t]:bv[24] = { 20 }:bv[24]) && (o201[t]:bv[384] = i222[t]:bv[384]) && (o206[t]:bv[8] = { 0 }:bv[8]) && (o210[t]:bv[8] = { 0 }:bv[8]) && (o214[t]:bv[8] = { 0 }:bv[8]) && ((i201[t]:bv[24] - o200[t]:bv[24]) = { 81 }:bv[24])
```

C5:

```tau
(o202[t]:bv[8] = { 0 }:bv[8]) && (o206[t]:bv[8] = { 0 }:bv[8]) && (o210[t]:bv[8] = { 0 }:bv[8]) && (o214[t]:bv[8] = { 0 }:bv[8])
```

C6:

```tau
(o202[t]:bv[8] = { 0 }:bv[8]) && (o206[t]:bv[8] = { 0 }:bv[8]) && (o210[t]:bv[8] = { 0 }:bv[8]) && (o214[t]:bv[8] = { 0 }:bv[8]) && (o232[t]:bv[8] = { 0 }:bv[8]) && (o234[t]:bv[8] = { 0 }:bv[8])
```

C7:

```tau
(o200[t]:bv[24] != { 20 }:bv[24])
```

## Independent current-node follower

Fourteen checks passed with 0 errors in 798.736711s on Tau 0.8.6. The base is `2cd0188`, the B02 view branch rebased on main `920e551`; it does not contain B01 settlement.

- split install canonical state matches independent follower.
- split transfer canonical state matches independent follower.
- follower process_new_block had no proposer commit artifact.
- split worker payment outputs match proposer/follower.
- one-block-longer side branch won the tiny reorg.
- post-reorg canonical state matches side proposer/follower.
- replayed side-branch worker payment outputs match side proposer/follower.
- follower restart reconstructed the same canonical state.
- full block replay reproduced the same canonical state.
- full replay reproduced side-branch worker payment outputs.
- allowance install canonical state matches independent follower.
- allowance draw canonical state matches independent follower.
- allowance follower used no proposer commit artifact.
- allowance worker payment outputs match proposer/follower.

Each block crosses the boundary as canonical JSON. The follower uses a new process and SQLite database, `Block.from_dict` and `process_new_block`. Every observed follower commit-artifact claim returned `artifact_present: false`. Restart and full replay match. The one-block-longer side branch wins and its replayed worker outputs match.

The probe uses a disclosed Windows loopback worker-result transport because main's `pass_fds` transport is unavailable there. Zero-only sequence entries are normalized; nonzero sequences and all compared consensus hashes remain exact. Split uses default 60-second budgets. Allowance uses disclosed 180-second admission, communication and mining budgets after the default install timed out. These are local timeouts, not verdicts.

This proves the tested current op-0 path only. It is not B01 settlement, automatic sweeps or payment-record roots. Both sides run the same repository version. Full logs and serialized-block hashes are in `follower/follower_report.md` and `follower/follower_results.json`.

## Disclosed-hook settlement prototype

Five native scenarios passed in 641.873595s. The saved-artifact suite also passed 8 tests. This prototype uses real signed transactions, `sendtx`, `createblock`, real WorkerSession outputs and real balance overlays on base `920e551`. Probe SHA-256: `793692e167b3b971e374ff79b8ea6f1f4295eff0e77e472e2697eed35168ea4b`.

- Split: 100 becomes 20, 30 and 50 with one fee. An independent follower matches state, events and outputs without a proposer commit artifact.
- Composition: 1,000 becomes 800 free credit and a 200 holding. Three 50 draws leave 50. An empty due block returns 50 without Tau, a signature or a fee. An independent follower matches all five blocks.
- Two payers: two independent 200 holdings return to their own original payers, not one shared refund account.
- Invalid arrival self-route: no transaction, balance, holding, sequence use or fee survives.
- Invalid created terminal fields: the parent arrival and created step roll back together.

This is not production B01 integration. The output bridge and sweep use narrow local hooks. Rules are static out-of-band fixtures. Holding metadata is in memory on lifecycle copies and principal uses synthetic balance accounts. Main's state root does not commit that metadata. Worker preflight order is not final production order. Only one hooked signed transaction is allowed per block.

There is no production install path, durable payment schema or state root, current `o5` integration, deterministic meter, admission preview, queue limit, new RPC type, restart, snapshot or fork test. Split and composition have independent followers; the other three scenarios are proposer-only. The complete hooks and nonclaims are in `settlement_prototype/settlement_report.md`; raw blocks, outputs, balances and events are in `settlement_results.json`.
