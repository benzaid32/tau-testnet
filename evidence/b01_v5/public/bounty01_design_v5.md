This replaces my Bounty 01 design in comment 7356131281. It answers the five points in review 7550179278. It also adds the payment record commitment asked for on 10 Dec. I ask for design approval for all five stages. No code PR is open.

The main changes are four atomic legs in one rule step, automatic block sweeps, and a terminal return that needs no rule run, signature, fee balance or current account policy.

The text evidence is https://github.com/IDNI/tau-testnet/issues/34#issuecomment-7356111535. The exact check inputs and node-path evidence are https://github.com/IDNI/tau-testnet/issues/34#issuecomment-7781181769. They have the exact rule texts, v0.8.6 checks, install times, worker steps and real `sendtx` and `createblock` measurements. The node measurements are probe results, not a claim that the new payment handler is already implemented.

## The five review asks

| Ask | Answer |
|---|---|
| Three-way split, steps and fees | One arrival step writes three pay legs. "Three-way split" gives every balance and fee. |
| Automatic offline refund | A holding has an immutable terminal time and return address. The block sweep returns the principal directly. No `rule_wake` exists. |
| Ceilings on current main | Deterministic limits are block checks. A local timeout gives no verdict and no vote. "Limits and local failures". |
| Slowest text and install limits | The evidence has every text and query time. "Installation" gives the exact shape, size, query and work limits. |
| Node-path step time | The evidence separates a warm worker step, a cold build, transaction admission and full block creation. |

## The action

A rule reads one fixed input map and writes one complete action. The node has no rent, allowance, split, royalty or refund handler.

One action has four legs. Leg `k`, for `k = 0..3`, uses:

| Output | Meaning | Width |
|---|---|---:|
| `o200+4k` | amount | 24 |
| `o201+4k` | recipient or beneficiary | 384 |
| `o202+4k` | kind | 8 |
| `o203+4k` | slot for a new holding | 16 |

Kind 0 is unused. Its four fields must be zero. Kind 1 pays a rule-made credit. Kind 2 creates a holding. Pay and hold amounts must be positive. A pay leg uses slot 0. A hold leg uses slots 1 to 15 and names its beneficiary.

The other outputs are:

| Output | Meaning | Width |
|---|---|---:|
| `o224`, `o226` | next register 0 and register 1 | 24, 64 |
| `o228` | next ordinary wake, 0 sleeps | 64 |
| `o232` | close this holding | 8 |
| `o234` | refuse this event | 8 |
| `o236` | terminal time for a new holding | 64 |
| `o238` | terminal return address for a new holding | 384 |

The apply function is the same for every event:

1. Decode the complete output map.
2. Check every leg, address, slot and fixed-width conversion.
3. Check `sum(leg amounts) <= source amount` with host integers, not wrapped 24-bit addition.
4. On an arrival, reject a direct pay leg back to the receiving account. Other events may pay the owner, including a refund.
5. A close is only valid on a holding, and its legs must pay or hold the whole source amount.
6. Check the final holding count after closes and new holds. The limit is 64 per account.
7. Stage all balance, holding, register, policy-history and record changes. Commit all or none. Free-balance legs are checked in leg order 0 to 3. Each `o5` check sees the balance, spend totals and cooldowns staged by earlier legs. If one leg fails, every policy evaluation for that action is rolled back with it.

The parent action and all created initializations for its hold legs are one atomic payment event. A malformed or over-budget created step rolls back every sibling leg, new holding, register and policy-history change. It does not leave an uninitialized holding behind.

A rule-made credit starts no arrival rule. A hold leg snapshots the referenced slot's text, parameters and parties. Its holding id includes the event id and leg index, so two identical legs remain two holdings. An ordinary automatic wake cannot create a holding, so every automatic source uses exactly one metered step. Arrival and request actions can create holdings.

A created event may only write registers, an ordinary wake and the two terminal fields. It cannot pay, hold, close or refuse. On any other event the terminal outputs must be zero. On an account slot they are always zero.

For a new holding, a nonzero terminal time must be later than the current block time and the return address must be a valid public key. This rejects a wrapped `created + deadline`. An ordinary wake on creation must be zero or later than the current block time. On a later action it must be unchanged, zero, or greater than its old value. An account-slot update does not run a created step and cannot reset its registers or wake.

A close on a holding requires an empty remainder. An arrival's remainder goes to its free balance. A request or automatic action on free balance leaves the remainder free. A request or automatic action on a holding leaves the remainder in that holding.

For a signed event, `event_id` is `H("B01_EVENT_V1" || parent_block_hash || height || tx_index || tx_id || operation_index)`. A one-operation payment transaction uses operation index 0. A created subevent uses `H(parent_event_id || "created" || leg_index)`, and that hash is also the new holding id. An automatic event uses `H("B01_EVENT_V1" || parent_block_hash || height || lane || sweep_ordinal || source_key)`, where source key is the account slot or holding id. No event id uses the new block hash, so there is no hash cycle. Restart, replay and reorg derive the same ids from canonical order.

## Events and transactions

The event input `i200` is 1 for arrival, 2 for request, 3 for automatic ordinary wake and 4 for created.

**Arrival.** An ordinary signed transfer reaches an account with rule slot 0. The sender's current `o5` policy and original fee are checked first, as today. The arrival rule runs with the credit. Its source is the gross amount and its payer is the original sender. The rule can pay, hold, refuse or do nothing. Its unallocated remainder is the recipient's net credit.

**Request.** Anyone may submit a signed `rule_request` naming a holding, or an account and slot, an amount and a return recipient. The rule sees the signer and decides authorization. The signer pays the ordinary transaction fee. Any debit from the owner's free balance must also pass the owner's current `o5` policy for each actual pay or hold leg, using the leg recipient or beneficiary. A refusal leaves payment state unchanged.

**Automatic ordinary wake.** After user transactions and the existing retractable release, the node selects due account slots and nonterminal holdings. The rule runs without a signature. A payment from free balance must pass the owner's current `o5` policy for each actual pay leg. A short balance, refusal, policy refusal or deterministic step-work refusal leaves registers and wake unchanged. The fair cursor advances, so another source gets the next chance.

**Created.** The first installation of an account-slot lineage and every new holding get one initialization step. An update or a reinstall over a retained lineage gets none. A holding's terminal time and return address become immutable here.

The generic signed transactions are:

- `rule_install`, `rule_update` and `rule_remove`, signed by the owner and protected by the existing #33 guard and approval path. I request authority kind 12 because kinds 1 to 11 are used on main. The maintainer can assign another number.
- `rule_fund`, signed by the funder. It names account, slot, amount, beneficiary and expected rule version. The funder's current `o5` and ordinary fee apply. The new holding keeps that funder as its payer.
- `rule_request`, signed by any submitter. It pays one ordinary fee. The reference allowance accepts only its stored party.

There is no `rule_wake` transaction. An update changes later account-slot events but does not initialize that slot again. It inherits the slot's lineage id, immutable creation time, registers, ordinary wake, last execution event and height. Thus a new text must migrate the old register layout; it cannot reset a paid month or week by replacing the text. A configuration-only update references an accepted text hash. An update with new text is also an installation: it uses the one-install slot, full checks, meter allowance and install fee. Open holdings keep their old text, parameters, parties, creation time, registers, wake and terminal fields. Their execution lineage is independent of the account slot's lineage.

Removing a slot cancels ordinary wakes only while it is removed. It leaves a small lineage tombstone with the lineage id, immutable creation time, registers, last wake, last execution event and height. Reinstalling that account slot inherits those fields and runs no created step. The tombstone does not reference the old text. This prevents remove/reinstall from replaying a rule-local period. Main's `o5` history also remains intact throughout update, removal and reinstall. Removal never cancels a holding's terminal return. A referenced old text stays available until its last holding closes.

Every new signed type includes sender, sequence, expiry, fee limit, all rule fields and the genesis hash as its network id in the canonical signing preimage. Python, web-wallet and Android signing are updated together. A transaction cannot be replayed on another network.

## The input map

The fixed inputs are:

| Input | Meaning |
|---|---|
| `i2` | actual source, defined for every event below |
| `i5` | authoritative block timestamp |
| `i201` | gross arrival, requested amount or new holding principal; otherwise 0 |
| `i202`, `i203` | request signer and requested recipient; both 0 outside a request |
| `i204`, `i205`, `i206` | owner, beneficiary and original payer; inapplicable account-slot fields are 0 |
| `i207` | immutable creation time, defined for every event below |
| `i210`, `i211`, `i218`..`i221` | six stored parameters |
| `i214`, `i216` | current registers |
| `i222`..`i225` | four stored parties |
| `i226` | UTC month index, `year * 12 + month - 1` |
| `i227`, `i228` | current UTC day and days in this month |
| `i229`, `i230` | start of this UTC month and start of the next |
| `i231` | days in the next UTC month |
| `i232`, `i234` | stored terminal time and terminal return address; both 0 on account slots and before a holding's created step |
| `i236` | current stored ordinary wake; 0 before a created step |

Every event has one canonical input vector. Zero means the all-zero value at that input's fixed width, not an omitted input. The event-specific fields are:

| Event | `i2` | `i201` | `i202`, `i203` | `i204` | `i205` | `i206` | `i207` |
|---|---|---|---|---|---|---|---|
| Account arrival | gross arrival | gross arrival | 0, 0 | receiving owner | 0 | original sender | lineage creation time |
| Account request | current free balance | requested amount | signer, requested recipient | owner | 0 | 0 | lineage creation time |
| Account automatic | current free balance | 0 | 0, 0 | owner | 0 | 0 | lineage creation time |
| Account created | 0 | 0 | 0, 0 | owner | 0 | 0 | current block time |
| Holding request | current principal | requested amount | signer, requested recipient | owner | stored beneficiary | stored original payer | holding creation time |
| Holding automatic | current principal | 0 | 0, 0 | owner | stored beneficiary | stored original payer | holding creation time |
| Holding created | new holding principal | new holding principal | 0, 0 | owner | new beneficiary | new original payer | current block time |

The first account installation and every new holding set `creation_time` to the current block timestamp before their created step. Updates, remove/reinstall, snapshots, restart, replay and reorg preserve it. Created steps start with zero registers and wake. Account slots always have zero terminal inputs. Other holding events read the terminal values stored by creation.

A new holding's original payer is the arrival sender, the `rule_fund` signer, the owner for a hold funded from free balance, or the source holding's original payer for a hold funded by another holding. Its beneficiary is the hold leg's beneficiary. These values are stored before the created step and cannot change later.

The host, not the submitter, supplies `i2`. The requested amount `i201` can authorize less than the source but can never increase it. All calendar facts come from the same consensus header timestamp. The node supplies facts. It does not decide rent. Parameter values have optional signed minimum and maximum bounds in the generic slot configuration. Party constraints include public-key validity and an optional distinct-from-owner flag for each party. This lets the royalty configuration reject a rate at or above 10,000 basis points and a self-route at installation without a royalty-specific node branch. The reference route stays below 100 percent.

Only current `[t]` references are allowed. A text cannot keep hidden engine history through `[t-k]` or future operators. Rule state is explicit in the two registers and the stored wake.

## Payment ABI reservation

Governance activation reserves `i200` through `i255` and `o200` through `o255`, ABI version 1, for the isolated payment registry. Existing `i2`, `i5` and `o5` keep their main meanings. The band is not available to signed custom-input declarations, shared op-0 specifications, policy clauses or guards. A payment proof-only stream in an isolated install query is not a shared-rule use.

The activation transition runs after main's rule changes for that height. It scans the resulting canonical in-force specifications, declarations, policy clauses and guards. If any reads or writes a reserved stream, at any width, payment activation fails closed with `PAYMENT_ABI_CONFLICT`. There is no partial activation, new header encoding or capability advertisement. A later activation needs a clean canonical state.

After activation, admission and block apply use the same `PAYMENT_ABI_RESERVED` refusal for every new conflicting declaration or rule change. The check covers stream aliases and sticky width declarations, not only evaluated branches. Pending transactions are rechecked at activation. Payment-registry use is the only exception. A reorg derives activation and reservation from the canonical ancestor chain, so removing the activation restores the prior band state and restoring it reapplies the same conflict scan. Capabilities report the ABI version and activation state.

## Three-way split

An arrival of 100 has one rule evaluation and three pay legs:

| Leg | Action | Amount |
|---|---|---:|
| 0 | Pay A | 20 |
| 1 | Pay B | 30 |
| 2 | Pay C | 50 |
| 3 | Unused | 0 |

The original sender pays the ordinary fee `F` once. The sender's `o5` runs once on the original transfer of 100. The three rule-made credits start no more arrival rules.

The result is sender `-100-F`, A `+20`, B `+30`, C `+50`, proposer `+F`. Extra rule fees are 0. Created steps are 0. Later transactions and wakes are 0. One invalid leg rejects the whole arrival, so no subset can be paid.

The same interface can mix pay and hold legs. It does not need a synthetic holding or a later wake to finish a split.

## The reference texts

The exact texts, hashes and checks are in the two evidence comments. The scripts and raw artifacts are on my [public evidence branch](https://github.com/benzaid32/tau-testnet/tree/bounty-01-v5-evidence/evidence/b01_v5). It is evidence only, not a code PR.

**Split.** Mode 0 on an arrival of 100 writes the exact 20, 30 and 50 legs above. Mode 1 on an arrival of 1,000 writes one kind-2 leg that holds 200 for party 0 under the slot named by `i210`; the remaining 800 is the net free credit. Other inputs produce no movement. These are small fixed proofs of a three-recipient action and the mixed split used in the composition. Arbitrary rules can compute other recipients and amounts from the fixed inputs and stored parameters.

**Allowance.** Created sets both registers to 0. It sets terminal time to `created + i220`. Mode 1 returns the terminal principal to the original payer `i206`; every other mode returns it to the owner `i204`. A request from party 0 after `created + i219` and before the terminal time pays the smallest of the request, remaining weekly cap `i218` and holding amount. A request above the remaining cap pays only that remaining cap; a zero remaining cap pays nothing. Register 0 is the week's draw and register 1 is the week number. Subtraction guards the cap addition, and a separate guard rejects a wrapped lock time. A wrong party, early request or request at or after terminal cannot move money.

The deadline refund is not a due Tau branch. It is the generic terminal return. That is why an empty owner balance or a later blocking `o5` cannot trap the remainder.

**Calendar rent.** Created sets the first due time from `i220`. Party 0 is the landlord, `i218` is the amount and `i210` is the anchor day from 1 to 31. A payable wake must belong to the current UTC month, `i229 <= i236 < i230`, be due, and have an unpaid month marker. A funded account then pays one amount to the landlord. It records that wake's month and sets the next due time from the next month's start, its actual day count, the clamped anchor day and the original time of day. January 31 goes to the last day of February and returns to day 31 in March.

If a current-month occurrence is due but the balance is short, the rule writes no leg and leaves the occurrence marker and wake unchanged. The sweep can retry after funding within that month. If the stored wake is before the current month start, that occurrence expired: the rule pays nothing, leaves the marker unchanged and moves the wake to the current month's clamped anchor. That occurrence is paid only if it is still inside its own month. A January 31 wake first run on February 1 therefore skips January; it cannot count as an early February payment. One source pays at most one occurrence in a block and never collects missed periods together.

**Royalty.** On arrival it pays `floor(gross * i210 / 10000)` to party 0. The product uses an explicit 38-bit intermediate. A 24-bit amount times 10,000 fits that width, so the product cannot wrap. At 101 and 2,000 basis points, the artist gets 20 and the shop keeps 81. The configuration bound rejects a rate at or above 10,000. A zero or malformed destination and an arrival self-route are rejected by the generic action checks.

**Two-of-three work escrow.** Parties 0, 1 and 2 are pairwise-distinct reviewers. Party 3 is the worker. A first signed reviewer request records that reviewer's bit. A second distinct reviewer closes the holding and writes four atomic legs: worker pay, defect pay to the requested recipient, a warranty hold for the beneficiary, and the remainder to the owner. The rule sets a paid marker as well as closing the holding. An aliased reviewer, duplicate bit, wrong signer or short balance cannot settle. Creation stores the terminal return to the original payer. This fifth text has 12 passing direct native checks, including the exact four-leg payout and source conservation. Its host settlement remains a full-node implementation gate.

## Required composition

Alice has a split text in slot 0. Slot 4 has the allowance text, a cap of 50 a week, no lock, a 30-day terminal duration and mode 0.

1. A customer pays Alice 1,000. One arrival step pays or holds the requested shares. In this example leg 0 holds 200 under slot 4 for Alice and the remaining 800 is her net credit. The customer's signed transfer pays fee `F0` once.
2. One created step initializes the 200 holding. It stores Alice as terminal recipient and day 30 as terminal time. This second payment-rule step has no extra fee.
3. Alice makes three signed requests of 50 in weeks one, two and three. Each is one request step and pays its own ordinary fee, `F1`, `F2` and `F3`. The holding falls to 50.
4. The first block at or after day 30 returns 50 directly to Alice and closes the holding. It needs no signed transaction, no Tau step, no current `o5`, no owner free balance and no fee. Alice and the customer can both be offline.

A grant with two funders creates two holdings. Each keeps its own payer, registers and terminal fields. Partial draws name one holding. At the deadline each terminal return goes to its own original funder in mode 1. There is no shared refund slot and no pooled remainder.

## Automatic execution and ordering

A block applies work in this order:

1. User transactions in canonical block order.
2. Main's existing automatic retractable release.
3. The terminal payment return sweep.
4. The ordinary automatic payment-rule sweep.

The terminal sweep takes a snapshot of eligible holdings after the user transactions. It orders them by `(terminal_at, owner, holding_id)`, starts strictly after the persisted terminal cursor and wraps. It returns at most 32 holdings. Every selected return advances the cursor. A created holding cannot join the same block's snapshot.

A terminal return pays the whole remaining principal directly to the stored address and closes the holding. It does not evaluate Tau or `o5`. Its fee is 0. It always has a deterministic outcome and cannot be blocked by an expired rule, removed slot, empty service balance or failed engine worker.

The ordinary sweep then snapshots due sources and orders them by `(wake, owner, slot, holding_id)`. It starts after its own persisted cursor and wraps. It selects at most 8 metered rule steps. Automatic hold legs are invalid, so no selected source adds a created step. A source runs at most once in a block. Every selected deterministic attempt advances the cursor, including refusal and no-payment outcomes. New due work created by the sweep waits for the next block.

The scheduler keeps retry state separately from the rule's wake. A failed or no-payment attempt backs off by 1, 2, 4, 8, 16 and then 32 blocks, with 32 as the cap. There is no permanent suspension. A source principal or free-balance increase, owner policy-version change or rule configuration change resets the backoff early, and a successful action resets it. Even without such a change, the source runs again after the capped delay. A daily cap, cooldown or rule condition that becomes valid with consensus time therefore recovers without new funding. Thus an unfunded rent keeps its exact rule wake for retry, but costs at most one unpaid attempt per source per 32 blocks at maximum backoff. A local timeout creates no attempt and changes none of this state.

A permanently failing source cannot starve later sources. With `N` eligible terminal holdings and no new arrivals, one holding is reached within `ceil(N / 32)` due blocks. The ordinary lane has the same bound with 8 steps. These are queue bounds, not wall-clock promises.

A miner may seal an otherwise empty block when either lane is due. This extends main's `createblock(..., wake_if_due=True)` and its due check under the same chain lock. Payment work cannot add a user transaction to a block.

Main's idle mining interval is 30 seconds. That is the intended small-testnet cadence for the queue arithmetic. Timestamps are integer seconds. Main lets a proposer choose a timestamp up to its local clock plus 120 seconds, so a time-based return can be about two minutes early. The extra queue delay is at most `ceil(N / 32)` due blocks for terminal work or `ceil(N / 8)` for ordinary work. At this cadence, 100,000 simultaneous terminal returns need 3,125 due blocks, about 26.0 hours. The same ordinary-wake cohort needs 12,500 due blocks, about 4.34 days. One million ordinary wakes need 125,000 due blocks, about 43.4 days. Eight ordinary steps per block give 23,040 steps per day. The design does not hide this capacity or raise it from a wall-clock benchmark. If no proposer makes a block, there is no wall-clock guarantee. If arrivals exceed 32 terminal returns or 8 ordinary steps per block on average, the backlog grows and the RPC reports it instead of promising a fixed delay.

## Credit classes and policy

Arrival slot 0 runs only for ordinary signed transfers and, if #36 is later activated, claimed payments. It does not run for rule-made pay legs, terminal returns, refunds, faucet or genesis credits, fees, rewards, retractable releases or approval releases. This is single-hop routing. A royalty on a rule-settled sale must be included in the source rule because the pay leg does not run the payee's route again.

Receive routing is not an outgoing spend by the recipient. It appears as routing records and does not update the recipient's outgoing caps. A standing payment from free balance is an actual owner debit. Its current `o5`, spending counters and cooldowns apply once per actual pay leg when those streams are active. Fees stay outside spend caps. A draw or conditional close from an existing holding follows its snapshotted rule and does not rerun current `o5`. This is deliberate final authorization at holding creation. Later `o5` tightening cannot veto a third-party draw that the holding's stored terms already authorize. An owner who needs a revocable future payment must use a standing free-balance rule instead of creating that holding. A terminal return is also settlement of an existing holding, not a new spend authorization, so current `o5` is not consulted.

An account with arrival slot 0 accepts plain transfers only. A retractable park or approval request to it is refused at admission with `RECIPIENT_ARRIVAL_RULE`. A release must not later meet a rule that can refuse it. When B03 adds #76, the recipient hold-cap check runs first, then this arrival-rule check. Rule-made credits and terminal returns do not park funds and do not invoke #76.

## Fees

An applied install, update, remove, fund, request or arrival transaction pays its ordinary fee once under the existing fee rules. Installation also has a deterministic check fee based on text bytes and query count, covered by the signed fee limit.

A refused arrival, request or other signed payment event follows main's refused-transfer outcome: fee 0, no sequence use and no payment-state change. This includes rule refusal, malformed output, created-step failure and deterministic meter refusal. It is not an applied payment and has no payment-record leaf.

One originating transaction pays once for all its legs and created initializations. There is no per-leg fee and no second fee for a created step. Automatic ordinary work charges 0, including a failed attempt. Terminal returns charge 0. A holding never needs a fee reserve.

Automatic anti-spam control comes from reserved deterministic lanes and meter limits, not from the owner's remaining free balance. Automatic ordinary work has no separate proposer reimbursement. That is a deliberate tradeoff: the reserved mandatory lane is protocol work, and no payment can go to sleep because a fee or fee vote changed.

`getpaymentcapabilities` reports activation, engine pin, meter budgets, leg and lane limits, credit classes, clock semantics, fee behavior, reference text hashes and the royalty's floor rounding. Its request carries a capability version. An unknown version fails closed. The response has canonical JSON encoding with sorted keys and no whitespace. Its `response_hash` is the SHA-256 of that object with the `response_hash` field itself omitted. It includes `activated`, `deterministic_meter_available`, `spend_policy_active`, `cooldown_active`, `automatic_terminal_return`, calendar and missed-period semantics, cap and cooldown commit rules, positive-leg and rounding rules, all fee classes, and every consensus count limit. These values come from the same constants used by admission and block apply, not a second hand-written table. Before activation, `activated` and automatic-payment support are false and a wallet must not offer the feature. It must not report #30/#31 or meter support as active before those paths are active.

`getrulebook` and `getholdings` expose configuration, lineage id, status, principal, next ordinary wake, terminal time, last execution event and height, total executed and retry state. `getpaymentqueue` exposes due state, backoff and backlog. The CLI has install, update, remove, fund, request and history commands. There is no wake command.

## Installation

Payment texts have their own registry and stepping worker. They do not enter the shared op-0 application specification or consume its shared rule budget. Installation uses the real native `realizable` and `valid` operations in an isolated worker. It has these exact structural limits:

- Canonical UTF-8 text, at most 65,536 bytes.
- One pointwise `always` rule, at most 8,192 AST nodes and nesting depth 128.
- Only the documented input and output streams and widths. No reserved consensus streams, temporal lookback or future operators.
- All 23 outputs written in every branch. Four legs only, with kinds 0, 1 and 2.
- At most 64 supplied `(history, condition)` query pairs. Each pair is at most 8,192 bytes and all pairs together are at most 131,072 bytes. The node constructs the full `valid` formulas itself.
- Parameter bounds and all stored party addresses checked before the engine query.
- One installation per block.

The node runs shape, `realizable always (R)`, the exact runtime build, every supplied validity query, and one mandatory output-uniqueness query. For the uniqueness query the installer constructs `R'` by renaming all 23 outputs to fresh proof-only streams while leaving every input unchanged. It proves `always ((R && R') -> (O = O'))`, where `O = O'` is the conjunction of all 23 width-matched output equalities. Thus two satisfying evaluations over the same canonical input cannot choose different complete packets. Together with realizability and the all-output shape screen, this gives one complete output packet per input. The duplicate text and proof streams never enter payment state. Their build and query work count in the install meter.

Any F is a deterministic install refusal. A local timeout is no verdict. The host still checks every runtime action; `realizable` is not a proof that an action conserves funds. A direct native check proves uniqueness for the exact split text. A realizable control with two valid values for `o200` returns the expected F on the same uniqueness construction, so the check is not vacuous.

On the evidence machine, the four texts take 149.607 seconds together. Royalty is the slowest text at 85.329 seconds across 8 checks. Its wide-basis-point bound is the slowest single query at 81.140 seconds. A 60-second local ceiling therefore gives no verdict and retries on that machine; it must not become an install refusal. The exact per-query times are in evidence A.

The local install-result cache key is `(text hash, query-list hash, screen version, engine pin, meter version, governance budget set)`. A different key is checked again. An accepted registry row stores the deterministic `build_work` and install-query work vector. Later cache hits charge that registered miss vector; a cold run charges the meter's returned vector. Local cache state can skip native work but cannot change consensus accounting. Open holdings retain their accepted text. An engine pin change needs separate network governance and is not silently applied by this design.

Static shape limits do not prove bounded seconds. Tau v0.8.6 has no deterministic build or step meter and no mid-build callback. I will not claim that byte, node or depth caps provide that bound.

My original adversarial corpus has 16 texts and 69 queries. Of 85 fresh-process calls, 75 completed with 66 T and 9 expected-F results and no mismatch. Ten crossed the 25-second local censor and have no semantic verdict. The slowest completed native call was 21.907 seconds. Six exact-operation histories repeated three times kept their results while timings varied. These are observations, not a cache proof or deterministic work bound. Windows worker spawn failed on main's existing `pass_fds` assertion before evaluation, so this corpus adds no worker timing claim. Scripts, formulas and raw results are on the evidence branch.

Activation therefore requires a tau-lang addition with three operations: metered runtime build, metered step, and metered install query. Their protocol-facing results are:

- `meter_build(text, engine pin, meter version, build budget) -> {runtime, build_work} | over_budget`.
- `meter_step(runtime, canonical input, step budget) -> {outputs, step_work} | over_budget`.
- `meter_install(text, query list, install budget) -> {realizable, query results, install_work} | over_budget`.

Each work result is a vector of semantic counters, including parsing, normalization, solving and synthesis. Governance approves a cap for every counter; every dimension must fit. Block accounting sums the same vectors. There is no wall-clock-to-tick conversion. The meter must give the same outputs, work vector and budget result across platforms. A cache hit is charged like a miss, so cache state cannot change a verdict. A deterministic budget stop returns `over_budget` and no partial payment output; a local wall-clock timeout returns no verdict.

Cached over-budget outcomes have separate keys. A build key is `(text hash, engine pin, meter version, build budget)`. An install key adds the query-list hash, screen version and install budget. A step key is `(text hash, canonical input hash, engine pin, meter version, step budget)`. A text-only build outcome is never applied to a later step, and a step outcome on one input is never reused for another input. A local timeout writes no cached verdict.

The governance constants are per-text build work, per-event step work, total install work and block payment work. Their reference vectors and values must be published and approved with stage 1 before activation. I am not inventing a numeric unit conversion for a meter that does not exist yet.

The block accounting is deterministic: one install, at most 13 text builds and at most 32 payment-rule steps. Thus the payment work ceiling is the approved install allowance plus 13 build allowances plus 32 step allowances. Existing `o5` evaluation remains main's separate policy path. At most 64 payment legs also bound the number of added policy evaluations.

An install over its deterministic work budget is refused. A signed event over its step budget is refused atomically. An ordinary automatic event over its step budget gets a failed record and remains due. Terminal returns do not use the meter.

## Deterministic limits and local failures

The proposed protocol count limits are:

| Limit | Value |
|---|---:|
| Legs in one action | 4 |
| Applied legs in a block | 64 |
| Signed-event legs, including created events | 32 |
| Reserved automatic legs | 32 |
| Transaction-originated payment steps, including created | 24 |
| Reserved ordinary automatic steps | 8 |
| Total payment-rule steps in a block | 32 |
| Reserved terminal returns | 32 |
| New holdings in a block | 16 |
| Different payment text builds in a block | 13 |
| Text builds left for signed events, including install | 5 |
| Text builds reserved for automatic sources | 8 |
| Installations, including new-text updates | 1 |
| Open holdings per account | 64 |
| Payment-record leaves in a block | 256 |

A proposer leaves signed work that does not fit its reserved share for a later block. Signed events may use at most 24 steps, 32 legs and five text builds. Five builds let one parent text and four created holdings use five different texts. Eight steps, 32 legs and eight text builds stay available for the automatic snapshot even if fewer sources are due. The block meter budget has the same separation: signed work cannot consume the eight reserved build and step allowances. Automatic work is therefore never starved by user traffic. A received block that exceeds a mandatory count or deterministic meter limit is invalid.

Build and step work is reserved for the whole signed transaction, including its parent events and every created initialization, before inclusion. It never straddles a block boundary after partial settlement. If the whole transaction fits alone but not in the remaining block allowance, it waits with no payment record or state change. Per-sender sequence order is preserved. A created-step or meter failure still rolls back its parent and siblings exactly as the action rules require.

A single transaction whose own minimum need is above 24 steps, 32 legs or five text builds can never fit. Admission and block apply reject it as `NEVER_FITS`; waiting for another block cannot help. A transaction that fits alone but does not fit the remaining block capacity stays pending. Admission is a read-only preview on the current tip. Apply repeats every state and policy check, and the mempool rechecks pending events after each connected block. A preview never reserves balance, policy capacity or a sequence number.

A malformed action rejects its event atomically. It does not by itself make the whole block invalid. An automatic malformed action gets a failed record and no payment-state change.

A local timeout, worker loss, IPC failure, memory pressure or unavailable evaluator is different. The node has no semantic verdict. It commits nothing for that local apply attempt and does not accept the block now. It may retry later. On proposal it can defer a slow signed transaction. A timeout during mandatory automatic work aborts that local block build. There is no payment-block vote, quorum vote or new finality rule in this design.

## Payment records and payee proofs

From activation the block header has `payment_records_root` and `payment_state_root`. The header encoding changes only at the governance activation height. Old blocks keep their old encoding. New blocks always carry both roots, including empty roots.

The canonical leaf set records actual balance or holding deltas, not a second copy of gross value. An arrival has its source debit, free-credit remainder, pay-leg credits and hold-leg principal entries. Gross arrival is a field on the source event, not another credit. A holding draw has a holding debit and a free credit. A terminal return has the same two delta kinds. Fees have their own debit and proposer credit. An attempted automatic outcome with no movement has one zero-amount `auto_result` leaf. Each record carries event id, block position or sweep ordinal, source and holding ids, rule hash, account, counterparty, record kind, amount, fee source, reason and resulting holding ids.

The unique leaf key is `(account, event_id, record_kind, leg_index, direction, counterparty, holding_id)`. Non-leg records use leg index 255. This separates source debit, net credit, fee and automatic-result records even when they share an account and event. Leaves are sorted by that full key and hashed into a Merkle tree. A payee can ask for its contiguous account range in a block and get the leaves, Merkle proofs and predecessor or successor boundary. That proves inclusion and completeness for that payee in that block. An empty range has the same boundary proof. History sums only actual delta kinds, so gross, net and routed amounts are not double-counted.

The leaf encoding is fixed-width binary with explicit version and length. The key is 163 bytes: 48 account, 32 event id, 1 kind, 1 leg index, 1 direction, 48 counterparty and 32 holding id. The largest body is 240 bytes: source and holding ids, rule hash, block position, amount, gross, fee, fee source, reason, a count and at most four resulting holding ids. Version and length add 3 bytes, so no leaf exceeds 406 bytes. Integers are big endian, reasons and kinds are enums, and no text string is allowed in a leaf.

A block has at most 256 leaves, so its largest leaf payload is 103,936 bytes. A full-block Merkle proof has at most 8 sibling hashes, or 256 bytes beside the leaf and path. An empty account range needs only its two boundary proofs. A complete range response is never larger than all 103,936 leaf bytes plus two proofs and small range metadata. A received block with more leaves or an oversized leaf is invalid.

`getpaymenthistory` paginates by the full unique leaf key `(height, account, event_id, record_kind, leg_index, direction, counterparty, holding_id)` and returns the canonical head hash. A reorg makes the old answer noncanonical. A pruned node returns `pruned` for unavailable history, never a false empty list. The account index is derived and disposable; the header root and canonical blocks are the proof source.

`payment_state_root` commits the registry, account books, lineage tombstones, open holdings, fair cursors and retry rows. These are incrementally updated keyed Merkle roots, so a block does not rehash every account. Main's existing Tau policy history, spend totals, cooldown state and engine-state commitment remain the source for `o5`; B01 adds no second spend counter. The record root commits outcomes. Admission, local previews, deferred work and local timeouts create no record and change no counter. Only block application commits them.

## Persistence, restart and reorg

The versioned tables are:

- Text registry: text, query list, screen version, accepted engine pin, meter version, deterministic build work and install-query work vector.
- Account rule books and lineage tombstones: lineage id, immutable creation time, slot version, text hash, parameters, bounds, parties, registers, ordinary wake, last execution event and height. A tombstone omits the live text and configuration references.
- Holdings: stable id, owner, slot, payer, beneficiary, immutable creation time, principal, snapshotted rule configuration, registers, ordinary wake, terminal time and terminal address.
- Scheduler: terminal and ordinary cursors, backoff and failure counts.
- Derived payment records and payee index, keyed by canonical block.

Snapshots and the payment-state root include the first four. Main's existing Tau policy snapshot covers policy history, spend totals and cooldowns. The local install cache is not consensus state. Replay rebuilds all rows in block order. A reorg drops the fork's registry, books, holdings, scheduler rows and record index entries, restores the snapshot at the common ancestor and applies canonical blocks. Dropped-fork texts, holdings and cursors cannot survive.

Only an applied event mutates balances, spent totals, occurrence markers, registers or scheduler state. A refused signed event and a local timeout mutate none of them. A selected automatic failed attempt is an applied scheduler outcome: it writes its zero-amount record, cursor and retry row but no rule register or payment balance. Terminal returns and automatic records are regenerated identically on replay.

## Execution and storage cost as usage grows

One block has fixed count ceilings and, after the meter dependency is met, a fixed deterministic payment-work ceiling. Step cost depends on the text, not the number of accounts. Parameters let one text serve many users.

An account has 16 slots and at most 64 open holdings. A closed holding is removed. A lineage tombstone has a fixed 128-byte value, including creation time and zero padding, and a 49-byte account/slot key. It excludes database and Merkle overhead and replaces the live slot row. There are at most 16 per account. It cannot be pruned while remove/reinstall replay must remain impossible. Terminal and ordinary queue scans use due indexes and persisted cursors; they do not scan every account. Each registry row has deterministic references from account slots and open holdings. When its last reference closes or is removed, that text and query row leaves consensus state in the same block. Its text remains in the canonical install transaction for replay. A local cache may keep it longer. Thus registry growth follows live configurations, not every text ever installed.

Canonical record storage grows with the number of movements and automatic attempts. At the 256-leaf and 406-byte ceilings, 86,400 maximally dense blocks, about 30 days at 30 seconds, contain 8,980,070,400 leaf bytes, about 8.36 GiB. That figure excludes database and derived-index overhead; it is a payload bound, not a claim about real traffic. The two 32-byte payment roots in each header add 5,529,600 bytes over the same span. Headers remain the proof anchor. An archive keeps the payloads. A pruned node can drop old derived records and proof indexes and answer `pruned`; it can rebuild a range from canonical blocks. Cache size is locally bounded. Eviction can cost time but cannot change meter accounting or a result.

## Requirement map

The four payment reference texts and the work-escrow text are direct native evidence. The host model covers accounting and lineage only.

[Public CI run 49904892867](https://github.com/benzaid32/tau-b01-ci/actions/runs/49904892867) is green on mirror commit `cd7ecd0`. It passes the host model and settlement-artifact checks on Ubuntu and Windows. On Linux it repeats the original 53 checks with 0 unexpected, all 12 escrow checks, all 3 uniqueness checks, and 85 fresh stress calls with 0 mismatches. Two stress timeouts are no verdict. The native proof takes 146.289294s there. CI does not rerun the follower probe, the five settlement scenarios or the 100-minute universal royalty query.

A separate current-node probe passed 14 checks with independent processes and databases for split and allowance. It covers canonical block import, worker outputs, restart, full replay and a one-block-longer reorg without proposer commit artifacts. It measures current op-0 evaluation only, not B01 settlement.

A disclosed-hook settlement prototype also passed five scenarios through real signed transactions, `sendtx`, `createblock`, real worker outputs and real balance overlays. It covers the 20/30/50 split, the 1,000 to 800 plus 200 composition, three allowance draws, separate terminal returns for two payers, and atomic refusal of an invalid arrival and invalid created terminal fields. Split and composition also match independent `process_new_block` followers without commit artifacts.

That prototype uses a static out-of-band rule fixture, in-memory holding metadata and narrow local apply and sweep hooks. It has no production install path, durable payment schema, payment-state root, current `o5` integration, deterministic meter, queue limits or public RPC. It does not test restart, snapshots or forks. Production settlement, durable follower apply, RPC and scale cases remain implementation gates until their stage PRs run.

| Request | Mechanism and evidence |
|---|---|
| #34.1 monthly at most once | Calendar rent text and month marker, native checks. Update and reinstall inherit the marker. |
| #34.2 early, late and duplicate execution | Wake window and expired-occurrence branch, native checks. Full-node admission/apply tests remain. |
| #34.3 any party can trigger, terms stay fixed | Anyone can sign `rule_request`; automatic work needs no trigger. The node supplies facts and checks signed configuration. |
| #34.4 cancellation | Remove stops ordinary wakes while removed. Reinstall is a new signed authorization and inherits lineage. Holdings still return at terminal. |
| #34.5 insufficient funds | Atomic action, unchanged marker and wake, capped retry. Native rule checks plus host-model funding recovery. |
| #34.6 replay and network reuse | Canonical event ids, sequence rules and genesis hash in every new signing preimage. |
| #34.7 current policy exactly once | Staged current `o5` per actual free-balance leg, with all legs atomic. Fees stay outside caps. Full-node policy tests remain. |
| #34.8 admission and apply agree | Read-only preview, apply-time recheck, canonical order, mempool recheck and `NEVER_FITS`. |
| #34.9 capability before wallet use | Versioned canonical capabilities fail closed and report inactive support as false. |
| #35.1 and #35.2 floor route, offline payee | Arrival royalty text and real native 101 at 2,000 bps gives 20 and 81. No wallet is online at receipt. |
| #35.3 no bypass | The ordinary credit itself runs arrival slot 0 in the same apply path. |
| #35.4 self-route, bad key, over-rate and recursion | Installation bounds plus generic action checks and single-hop credit classes. Native controls cover the rule cases. |
| #35.5 protected update and removal | `rule_install`, `rule_update` and `rule_remove` use #33 authority kind 12 or the number assigned by the maintainer. |
| #35.6 gross, net, route and fee history | Actual-delta leaves separate source, net remainder, routed leg and fee. Payee proofs cover inclusion and completeness. |
| #35.7 replay, snapshot and reorg | Canonical event ids, state roots and ancestor snapshot restore. Host-model roots pass; full-node replay and reorg remain. |
| #35.8 capability semantics | Capability response includes credit classes, floor rounding, positive legs and one original fee. |
| #63 rule-computed payouts | The same fixed input map and four atomic legs support escrow, warranty, dividends and royalties without a host payment type. The two-of-three work escrow has 12 passing native checks for reviewer approval, alias and duplicate refusal, exact worker/defect/warranty/remainder legs and source conservation. Full-node escrow settlement remains an implementation gate. |

A 5,000-grant scale case uses independent holdings with independent payer lineage. It is bounded by the 64-open-holding limit per account and the terminal queue arithmetic above. The stage suite must measure it through real block apply and payee reads; the current native texts are not a 5,000-holding scale run.

## Tests

The stage PRs include at least these acceptance tests:

- `test_three_way_split_one_step_one_fee`
- `test_split_legs_apply_atomically`
- `test_one_invalid_leg_rejects_every_leg`
- `test_duplicate_hold_legs_have_distinct_ids`
- `test_unused_legs_cannot_move_value`
- `test_action_reject_leaves_state_unchanged`
- `test_close_and_new_hold_at_64_boundary`
- `test_created_cannot_pay_hold_close_or_refuse`
- `test_created_failure_rolls_back_parent_and_sibling_legs`
- `test_event_ids_cover_multi_operation_transactions_and_subevents`
- `test_canonical_input_vector_for_every_account_and_holding_event`
- `test_created_holding_source_amount_and_parties_are_canonical`
- `test_royalty_101_at_20_percent_gives_20_and_81`
- `test_royalty_product_does_not_wrap`
- `test_royalty_rejects_self_route_bad_key_and_over_rate`
- `test_work_escrow_second_distinct_reviewer_pays_four_atomic_legs`
- `test_work_escrow_duplicate_or_aliased_reviewer_cannot_settle`
- `test_work_escrow_short_balance_keeps_approval_and_principal`
- `test_rule_made_credit_starts_no_rule`
- `test_allowance_lock_cap_and_partial_draw`
- `test_allowance_same_week_and_new_week`
- `test_allowance_existing_spent_above_cap`
- `test_allowance_no_draw_at_terminal`
- `test_terminal_refund_empty_mempool_and_zero_owner_balance`
- `test_terminal_refund_with_rule_removed_and_o5_blocking`
- `test_terminal_refund_has_no_tau_step_and_fee_zero`
- `test_terminal_two_payers_return_to_each_payer`
- `test_terminal_exactly_once_after_restart_replay_and_reorg`
- `test_rent_january_31_short_month_and_leap_year`
- `test_rent_short_balance_keeps_occurrence_and_retries`
- `test_rent_january_wake_on_february_first_skips_without_payment`
- `test_rent_late_wake_cannot_pay_next_month_early`
- `test_rent_at_most_one_occurrence_per_source_per_block`
- `test_retry_backoff_cap_preserves_wake_and_limits_unpaid_work`
- `test_daily_cap_cooldown_and_rule_time_recover_without_new_funding`
- `test_remove_cancels_future_standing_payment`
- `test_terminal_cursor_cannot_starve_later_holdings`
- `test_ordinary_cursor_cannot_starve_later_sources`
- `test_payment_due_empty_block`
- `test_new_due_holding_waits_for_next_block`
- `test_block_over_leg_step_text_or_hold_limit_is_invalid`
- `test_user_work_cannot_consume_reserved_automatic_capacity`
- `test_single_transaction_over_signed_lane_is_never_fits`
- `test_parent_plus_four_created_distinct_texts_fits_signed_lane`
- `test_whole_event_work_never_straddles_block_boundary`
- `test_admission_preview_apply_rechecks_current_state`
- `test_automatic_failed_attempt_advances_cursor_but_signed_refusal_does_not`
- `test_refused_signed_event_has_zero_fee_and_unchanged_sequence`
- `test_deterministic_meter_over_budget_outcomes`
- `test_meter_reference_vectors_match_across_platforms`
- `test_cache_hit_has_same_meter_charge`
- `test_cached_verdict_key_includes_meter_budget_and_step_input`
- `test_local_timeout_has_no_verdict_and_commits_nothing`
- `test_install_shape_work_and_query_limits`
- `test_install_rejects_not_realizable_or_false_query`
- `test_install_rejects_ambiguous_output_packet`
- `test_install_uniqueness_query_uses_same_inputs_and_fresh_outputs`
- `test_payment_abi_activation_scans_in_force_conflicts`
- `test_payment_abi_reserved_at_admission_and_apply`
- `test_payment_abi_reorg_restores_pre_activation_state`
- `test_payment_abi_rejects_width_conflicts_and_aliases`
- `test_install_cache_key_includes_screen_queries_and_engine`
- `test_new_text_update_uses_full_install_path_and_limit`
- `test_registry_reference_reclamation_and_reorg_restore`
- `test_new_signed_types_reject_cross_network_replay`
- `test_payee_inclusion_and_completeness_proof`
- `test_payment_records_have_unique_keys_and_no_gross_double_count`
- `test_empty_payee_range_proof`
- `test_dense_block_leaf_encoding_and_proof_bounds`
- `test_history_pagination_uses_full_unique_leaf_key`
- `test_payment_history_reorg_and_pruned_response`
- `test_capability_unknown_version_fails_closed`
- `test_wallet_cannot_offer_before_activation`
- `test_capability_matches_consensus_constants`
- `test_capability_does_not_claim_inactive_spend_or_cooldown_support`
- `test_restart_snapshot_replay_and_deep_reorg_roots`
- `test_rule_update_keeps_open_holding_version`
- `test_rent_update_cannot_pay_same_month_twice`
- `test_allowance_update_cannot_reset_same_week_draw`
- `test_remove_reinstall_keeps_standing_lineage_and_runs_no_created_step`
- `test_update_lineage_survives_restart_replay_and_reorg`
- `test_creation_time_survives_update_reinstall_snapshot_restart_and_reorg`
- `test_open_holding_version_and_account_slot_lineage_are_independent`
- `test_arrival_account_refuses_park_and_approval`
- `test_current_policy_once_per_actual_standing_debit`
- `test_holding_draw_uses_creation_terms_after_o5_tightening`
- `test_four_legs_cannot_bypass_aggregate_policy_cap`
- `test_later_leg_policy_failure_rolls_back_every_leg_and_counter`
- `test_composition_split_allowance_draw_and_offline_terminal_refund`
- `test_full_rpc_cli_proposer_and_follower_path`

The native suite runs every reference text and query on the pinned engine. The full-node suite covers signed admission, block proposal, a separate follower apply, restart, replay, reorganization and record proofs. The evidence comment says what is measured now and what remains an implementation gate.

## Stages

1. **Payments the network starts.** Meter interface and activation gate, generic action and input maps, rule book, holdings, automatic sweeps, terminal mechanism, persistence, records, RPC, CLI, split and rent texts, docs and tests. $3,380.
2. **Spending limits.** Reusable allowance text, weekly cap, partial draws, new week and policy accounting. $1,420.
3. **Time-based restrictions.** Lock, terminal time, calendar rent, short-month cases and insufficient-funds retry. $1,380.
4. **Conditional refunds.** Terminal return to owner or original payer, two-funder case, removal and current-policy independence. $1,520.
5. **Combined rules.** Three-way and mixed pay/hold splits, royalty, two-of-three work escrow, the full offline composition, queue and meter evidence, complete payee proofs and user/operator/developer docs. $1,760.

The generic node path is built in stage 1. Stages 2 to 5 add reference texts, checks, tests and docs, not feature-specific payment handlers.

## Scope and limits

- Four legs per action and the other count ceilings are initial protocol proposals. The maintainer can change them before activation.
- Only pointwise rules with the documented map are admitted. This is the documented boundary for arbitrary valid Tau payment rules.
- Rule-made credits are single-hop. A payee cannot redirect or refuse a rule-made royalty under B01. B03 adds recipient controls separately.
- An account with an arrival rule takes plain transfers only. Retractable and approval releases are not routed.
- A holding with terminal time 0 and ordinary wake 0 can sleep by rule choice. The reference allowance always sets a terminal return.
- No fixed wall-clock refund time is promised without block production or when the stated arrival rate exceeds service capacity.
- Full B01 leg application, automatic sweeps, header record proofs and metered activation are not claimed as existing main code. They are the implementation after design approval.
- #47 and #76 remain B03 scope.
