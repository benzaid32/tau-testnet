# Payment rules: operator guide

This guide is for node operators and reviewers. The user guide is
[payment_rules.md](payment_rules.md). It covers the install, execute, remove and
close commands, the input and output map and the wallet flow.

Status: Bounty 01 design v3, under review. The wire names, the stream numbers
and the state root are fixed for this revision. A later change to any of them is
a hard fork.

## What a node stores

A payment rule is one record per account. The record has:

| Field | Meaning |
|---|---|
| `config` | The signed terms: owner, eight party slots, open-slot mask, trigger mask, period kind and length, first due time, hard end, refund slot, four caps, `o5_exempt` mask. |
| `version` | Starts at 1. Every update adds one. |
| `clause` | The Tau text, plus its blake3 hash. The text is also in the clause registry. |
| `next_due` | The next due point, or 0 when the rule has no due trigger. |
| `period_index` | The calendar bucket of the current counters. |
| `paid_this_period`, `paid_total`, `occurrences` | The counters the clause reads as `i9`, `i10`, `i11`. |
| `memory` | Four words the clause reads as `i19..i22` and writes as `o42..o45`. |
| `holds` | Up to 16 lots. Each lot has an amount, a release time and the block that made it. |
| `closed` | Set by a close. |
| `installed_at`, `updated_at` | Block times. |

The rule book sits on the consensus lifecycle. Its root joins the metadata hash
only when the book is not empty. A chain that never installs a rule keeps the
hash it had before this feature, so there is no regenesis and no migration of
old blocks.

The book is persisted in the `payment_rules_v1` table and in the lifecycle
snapshot payload. A restart, a block replay and a reorg rebuild the same book and
the same root. A snapshot taken before the first install restores an empty book
and the old hash.

## Install and update checks

Admission and apply run the same parser and the same normalizer. A field that
admission accepts is the field apply stores.

Static checks:

- At least one trigger. Only the bits 1, 2 and 4 are known.
- `period_kind` is `day`, `week`, `month` or `seconds`. `period_seconds` is
  used only for `seconds` and is at most 366 days.
- `first_due_at` is a positive time before `hard_end` when the rule has a due
  trigger. It is the schedule anchor and does not have to be after install; a
  past anchor makes the first due run fire in the install block.
- `hard_end` is after `first_due_at` and at most five years after install.
- `refund_slot` is 1 to 7. It is never an open slot.
- Slot 0 is the owner. Slots 1 to 7 are a fixed key or empty. An empty slot is
  open only when its bit is in `open_slots`.
- `max_per_run`, `max_total`, `max_occurrences` and `max_fee_per_run` are inside
  the chain integer bounds. A zero payment cap is allowed; it means the rule
  cannot pay, not that it is invalid.
- The clause is at most 8,192 bytes, contains one unit, writes only `o30..o45`,
  reads only the payment inputs and does not read `[t-1]`.
- The clause types every mapped stream at the payment pool's width.

The install also runs a dry run on the real engine:

- every enabled trigger;
- credit amounts 0, `max_per_run` and the maximum chain amount;
- execute amounts 1 and `max_per_run`;
- due amount 0;
- free balances 0, `max_per_run`, `max_total` and the maximum chain amount;
- the install time, the first due point and `hard_end - 1`;
- every open-slot set, with a shaped sample key.

A sample the host would refuse fails the install. A rule whose samples all write
zero installs with a `rule_never_pays` warning in the receipt. It may be dormant
or conditional.

An update keeps the version counters, memory and install time. It is refused
while any lot is held (`rule_has_hold`). The owner, the refund slot, the refund
party and the refund slot's `o5` exemption cannot change. A schedule change
moves `next_due` to the new anchor. Without a schedule change, an existing due
point survives while it is still in the future.

## Due sweep

The sweep runs once per block, after every transaction in the block. It reads
the adopted lifecycle, so a rule installed or credited in this block is visible.
A credit that lands at position 4 is available to the due run at the end of the
block. A credit at position 9 is not available to a due run before it.

Order: `(next_due, owner)`, at most 16 rules per block. The other due rules keep
their due point and run in a later block. A block with 17 due rules does 16 units
of clause work plus the transaction work; the 17th is not lost.

For each due rule:

1. Skip a closed rule.
2. Read `free = balance - held`. If the balance is below the held total, skip and
   log an error; this is a state that should be impossible.
3. Price the due fee with the fee rule, capped by `max_fee_per_run`.
4. Run the clause once with `i7 = 1`, `i1 = 0`, `i2 = free - fee`.
5. Apply the payments, the release from held, the new hold and the close, all or
   none.
6. Charge the fee from free balance only. The payee is the fee beneficiary, or
   the proposer when no beneficiary is set.

A due run that returns no payment, no hold and no close is still a run: the host
moves `next_due` to the next anchor and charges the fee. This is the "nothing to
pay this period" case in the walkthrough. A due run that is refused, for example
`source_short` or `fee_over_cap`, moves nothing and retries at the same due
point in a later block.

The host does not catch up missed periods. One due point runs at most one
occurrence. If a rule wants catch-up, the clause can accept an execute that names
the missed period in executor data.

A held lot's release time is a bound. The rule still has to write the payment
after the release time. A locked lot cannot pay. When the rule has a due trigger,
the earliest release time is also a wake-up: the host moves `next_due` to it, so
the released lot is spendable without an execute.

## Fees

All five wire types are fee-bearing. The transaction fee is the normal network
fee for the sender: the owner for install, update and remove; the executor for
execute; whoever submits the close.

The due fee comes from the owner's free balance and is capped by
`max_fee_per_run`. A fee over the cap skips the run and leaves the due point
open. The held balance is never charged a fee, and a fee shortfall never creates
debt.

A rule release to slot 0 adds no payment fee. A payment to another party is a
normal payment, and it checks `o5` unless the slot is exempt.

## `o5`

Every debit from free or held passes the owner's current `o5` clause unless the
slot is in `o5_exempt`. A credit split does not pass `o5`: the owner signed the
receive rule, and the split is part of accepting the credit. This is the #35
rule that stops a payer from bypassing the recipient's policy with a normal
transfer.

`o5` runs in the apply pool, not the payment pool. The clause sees the standard
`i1`, `i5` and `i18..i25` facts and writes `o5`. A refusal moves nothing. The
refund slot's exemption is fixed at install, so an update cannot turn a gated
refund into an ungated one.

## Replay, reorg and restart

The engine applies a payment transaction inside a journal branch. A rejected
transaction discards the branch: no rule, no hold, no counter and no balance
move survive. A due run is part of the block apply and has no transaction of its
own.

Replay runs the same clause text, the same inputs and the same host checks. A
node without Tau can replay the stored state but cannot re-run a clause; the
state-hash check catches a divergence. A reorg rebuilds the book from the
canonical blocks and restores the same root.

Persistence writes the full record: config, version, clause, hash, schedule,
counters, memory, holds and closed flag. The snapshot payload carries the same
fields. A wrong clause hash is refused at load.

## Failure reasons

The reason is stable and appears in the receipt or the RPC error code.

| Reason | Meaning |
|---|---|
| `rule_not_found` | No rule for the account. |
| `rule_exists` | A second install. Use update, or apply routes it to update. |
| `rule_closed` | The rule is closed, or `hard_end` passed. |
| `rule_has_hold` | An update while lots are held. |
| `rule_not_applied` | The clause did not build. Hard rejection at apply. |
| `rule_validation_failed` | A dry-run sample was refused. Hard rejection at apply. |
| `rule_eval_failed` | The clause raised during a run. |
| `rule_out_of_bounds` | A sample or run wrote outside the slots, the bounds or the release time. |
| `rule_clause_structure` | The clause shape is not one accepted unit. |
| `rule_clause_too_large` | The clause is over 8,192 bytes. |
| `rule_shape` | The config shape is wrong. |
| `config_invalid` | A field is out of range or inconsistent. |
| `not_due` | A due run before the due point, or an execute on a rule with the wrong time. |
| `not_hard_end` | A permissionless close before `hard_end`. |
| `trigger_disabled` | The transaction uses a trigger the config does not enable. |
| `stale_version` | An execute was built for an older version. |
| `source_short` | The payments plus the hold exceed the run source. |
| `max_per_run` | The run is over `max_per_run`. |
| `max_total` | The run is over `max_total`. |
| `max_occurrences` | The run is over `max_occurrences`. |
| `fee_over_cap` | The due fee is over `max_fee_per_run`. |
| `fee_short` | The free balance cannot pay the due fee. |
| `hold_lot_limit` | The rule would keep more than 16 lots. |
| `open_slot_not_open` | An execute named a key for a slot that is not open. |
| `party_missing` | A paid slot has no key. |
| `refund_slot_locked`, `refund_party_locked`, `refund_exempt_locked` | An update tried to change the fixed refund terms. |
| `state_invalid` | The stored record failed a consistency check. |

## Failure policy

| Event | Result |
|---|---|
| Install or update clause does not build, or a dry-run sample is refused | Hard block rejection. The block is invalid. |
| Other install, update, remove or close refusal | The transaction is included as failed, pays no fee and changes no state. |
| Execute run refusal | The transaction is included, the normal fee is charged, the run moves nothing. |
| Credit rule failure | The whole credit transaction is rejected. |
| Due run refusal | Skipped, retried at the same due point. |

The hard rejection for a bad clause is deliberate. A soft no-op would let a
proposer pay a fee, put a broken rule text in a block and leave two nodes
disagreeing about what was installed.

## Rollout

The feature adds five transaction types and one RPC. Old nodes do not know the
types; a mixed-version network will refuse them at admission and can fork at
apply. Upgrade every validator before the first payment transaction. There is no
activation height in this revision.

The state root change is gated on the book being non-empty. A network that never
uses payment rules keeps its old hash. A network that uses them must run this
version everywhere.

## Monitoring

Useful logs:

- `Payment rule installed/updated/removed/closed` with the owner prefix and the
  version.
- `Payment due run ... paid=... held=... next_due=... fee=...` once per due run.
- `Payment due run skipped ...` on a refusal, with the reason.
- `Payment rule ... holds ... but has ...` when the held total is above the
  balance. Treat this as a bug.

Useful reads:

- `getpaymentrule <owner>` for the full record and pending payment transactions;
- `getaccountstate <address>` for `chain_balance`, `held_balance`,
  `free_balance` and `available_balance`;
- `gettxstatus <hash>` for the receipt, the legs and the hold.

Capacity per block: 16 due runs, each one Tau step. Capacity per account: one
rule, eight party slots, 16 hold lots, four memory words, an 8 KiB clause.
Storage per rule is the record plus the clause, and the clause is stored once in
the registry per hash.
