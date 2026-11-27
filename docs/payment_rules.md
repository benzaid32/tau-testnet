# Payment rules

A payment rule is one Tau clause attached to one account. The account owner
signs the clause and its config once. From then on the clause decides what the
account pays, when it pays, what it holds back and when the whole arrangement
ends. Nobody has to be online for a due payment: the node runs the clause.

There is exactly **one rule per account**. Installing again replaces it as an
update, and the update keeps the counters and the install time. A rule is not a
shared rule and does not touch the account's user-rule stream; it writes only
the payment outputs `o30..o45`.

This is a Bounty 01 design under review. The stream numbers below are the
design's proposal; the host and the tests use them consistently.

## What the owner signs

Two things: the **config** and the **clause**.

| Config field | Meaning |
|---|---|
| `owner` | The account. Must be the transaction sender. |
| `parties` | Eight entries. Slot 0 is the owner. `""` is an empty fixed slot. |
| `open_slots` | Bitmask of slots filled per run by the executor. Bit 0 is never open. |
| `triggers` | Bitmask: due `1`, credit `2`, execute `4`. At least one. |
| `period_kind` | `day`, `week`, `month` or `seconds`. |
| `period_seconds` | Window length for `seconds`; `0` for the calendar kinds. |
| `first_due_at` | Unix time of the first due point, and the schedule anchor. |
| `hard_end` | Unix time after which the rule can only be closed. At most five years after install. |
| `refund_slot` | Fixed slot that receives the remaining held balance on close. Cannot be open. |
| `max_per_run` | Cap on one run's payments plus releases. |
| `max_total` | Lifetime cap. |
| `max_occurrences` | Lifetime cap on runs that paid something. |
| `max_fee_per_run` | Cap on the due run's network fee. |
| `o5_exempt` | Bitmask of slots that skip the owner's `o5` policy. |

The clause sees this input map on every run:

| Input | Value |
|---|---|
| `i1` | Trigger amount: gross credit, requested execute amount, or `0` for a due run. |
| `i2` | Free balance. |
| `i3` | Held balance whose release time has passed. |
| `i4` | Held balance still locked. |
| `i5` | Block time, UTC seconds. |
| `i6` | Block height. |
| `i7` | Trigger: `1` due, `2` credit, `3` execute. |
| `i8` | Period index: UTC day, ISO week, UTC month or the fixed-seconds window. |
| `i9` | Paid in this period. |
| `i10` | Paid in total. |
| `i11` | Number of runs that paid. |
| `i12` | Sender on credit, executor on execute, `0` on due. |
| `i13` | Weekday, `0` = Monday. |
| `i14` | Hour, `0` to `23`. |
| `i15` | Day of month. |
| `i16` | Days in this month. |
| `i17` | Next release time of a held lot, or `0`. |
| `i18` | Install time. |
| `i19..i22` | Rule memory, four slots. |
| `i30..i37` | Party keys, one per slot. |
| `i40..i47` | Executor data, eight words. |

It writes this output map:

| Output | Value |
|---|---|
| `o30..o37` | Amount to that party slot. Zero means no payment. |
| `o38` | `1` closes the rule now. |
| `o39` | Amount to hold from this run's source. |
| `o40` | Release time for the new hold. `0` means released at once. |
| `o41` | Next due time. `0` means the host uses the next period. |
| `o42..o45` | New rule memory. Write a slot back to keep it; `0` clears it. |

`o30+k` pays slot `k`. Slot 0 is the owner: a slot-0 amount on execute or due
is a **release** from held to free, not a third-party payment. On a credit, slot
0 is the owner's own share and does not count as a payment. The clause never
writes the owner's net; the host keeps it as free balance.

The clause cannot write an address, the config, the caps or the parties. A
missing output is `0`. Amounts in examples are whole units; the chain uses base
units.

## When the clause runs

**Credit.** The recipient's rule runs inside the transfer that credits the
account, before the money is spendable. The payer pays one normal transfer fee.
The run sees the gross in `i1` and the sender in `i12`. It can pay slots and
hold part of the gross; the rest becomes free balance. A credit run does not
check `o5`: the payer is already constrained by the recipient's rule, so a split
cannot be pushed past it.

**Execute.** Anyone may ask the rule to pay. The transaction names the owner,
the rule version, the request amount, any open-slot keys and up to eight data
words. The rule sees the request in `i1`, the executor in `i12`, and runs. A
stale version fails the run rather than paying under a rule the executor did
not inspect. The transaction is included, its fee is charged, and its receipt
says the run failed. Nothing moves on a failed run.

**Due.** After every transaction in a block, the node looks for rules whose
`next_due` is at or before the block time. At most 16 rules run per block; the
rest stay due and retry in the next block. The due run pays the network fee
from the owner's free balance, up to `max_fee_per_run`, and only after the fee
does the clause's payment source become available. A failed due run leaves the
due point open, so it retries.

A rule can move its own due point by writing `o41`. The host refuses a value
less than one hour after the block or later than `hard_end`; this lets a rule
schedule a one-off deadline run without a new host feature. With `o41 = 0` the
host uses the next period anchor.

## Source of funds, caps and `o5`

On a credit, the source is the credit itself: payments plus hold cannot exceed
`i1`. On execute and due, the source is the released held balance plus the free
balance, minus the due fee on a due run. A run that asks for more than its
source is refused and moves nothing.

Every run is checked against `max_per_run`, `max_total` and `max_occurrences`.
A payment to a party other than the owner is also checked against the owner's
registered `o5` clause, exactly like a normal transfer from that account, unless
the slot is in `o5_exempt`. A release from held to the owner is not exempt from
`o5` either; the owner can install an exemption for the slot if the release
should not be gated.

Held money is real balance that the owner cannot spend. A normal transfer,
another payment run and the fee settlement all see `free = balance - held`, so a
held lot can be released only by the rule that created it, or refunded by
`remove`/`close`.

## Ending a rule

**Close.** The clause writes `o38 = 1`. The node pays the slots, releases every
remaining held lot to the refund slot and closes the rule. A payment the clause
writes to the refund slot is the refund; the close releases only the remainder.
A slot-0 release adds no payment fee; the run still pays the normal network fee.

**Hard end.** At or after `hard_end` no trigger runs. Anyone may submit a
`payment_close` transaction. It refunds the remaining held balance to the
refund slot and closes the rule. The sender of that transaction pays its fee.

**Remove.** The owner may remove the rule before `hard_end`. Every held lot is
refunded to the refund slot and the rule is deleted. Removing is a state change
with no payment; the owner pays the transaction fee.

The refund slot and its key are fixed for the life of the rule. The refund
slot's `o5` exemption is fixed too, so an update cannot turn a gated refund into
an ungated one.

## Installing and updating

`install` runs the clause on samples before it stores anything:

- each enabled trigger;
- amounts `0`, `max_per_run` and the maximum chain amount for credit; `1` and
  `max_per_run` for execute; `0` for due;
- free balances `0`, `max_per_run`, `max_total` and the maximum chain amount;
- the install time, the first due point and `hard_end - 1`;
- every open-slot set, with a shaped sample key.

A sample that the host would refuse fails the install. A rule whose samples all
do nothing installs with a `rule_never_pays` warning in the receipt. A second
install on an existing rule is routed to `update`, never a second object.

`update` bumps the version, keeps the counters and the install time, and refuses
while any money is held. It refuses a changed owner, refund slot, refund party
or refund-slot exemption. A schedule change moves `next_due` to the new anchor;
otherwise an existing due point is kept while it is still in the future.

## Failure policy

| Transaction | Clause does not build, or a sample is refused | Other refusal (no rule, stale version, hold in the way, hard end) |
|---|---|---|
| `payment_install` / `payment_update` | Block is invalid. The transaction is a hard rejection. | Included, no fee, no state change, receipt says why. |
| `payment_remove` / `payment_close` | n/a | Included, no fee, no state change. |
| `payment_execute` | Included, normal fee charged, run failed, nothing moves. | Same. |
| credit inside a transfer | Whole transfer is rejected. The payer cannot push money past the recipient's rule. | n/a (a failed run rejects the credit). |
| due run | Run skipped and retried next block. | Run skipped and retried. |

The hard rejection on a bad clause is deliberate: a soft no-op would let a
proposer include a transaction that pays a fee and leaves a broken rule text in
the block, with two nodes disagreeing about what was installed.

## Reading a rule

`getpaymentrule <owner>` returns the signed config, the clause and its hash, the
schedule, the counters, the held lots and the closed flag, plus any payment
transactions for that owner still in the mempool. `held_total` is included when
lots exist. Use `tau-testnet payment show [address]` as a shortcut.

`getaccountstate` now reports `held_balance` and `free_balance` alongside
`chain_balance`. `free_balance` is what the account can spend or pay fees with;
`available_balance` also nets pending outgoing transfers and fees.

## CLI

```bash
# Install. The config is a JSON object; the clause is a Tau file.
tau-testnet payment install --key alice --config-file rent.json --rule-file rent.tau

# Update the clause or config. Refused while money is held.
tau-testnet payment update --key alice --config-file rent2.json --rule-file rent2.tau

# Remove before hard_end. Refunds every held lot.
tau-testnet payment remove --key alice

# Execute. Anyone may send this; the signer pays the fee.
tau-testnet payment execute --key agent --owner <alice> --version 3 --amount 500

# Close after hard_end. Anyone may send this.
tau-testnet payment close --key agent --owner <alice>

# Read.
tau-testnet payment show <alice>
```

Every submit command takes the usual `--fee`, `--expiry`, `--expire-in` and
`--expire-at-height`. Without `--fee` the CLI asks the node for an estimate.

An install config for a monthly rent rule with a landlord at slot 1:

```json
{
  "owner": "<alice>",
  "parties": ["<alice>", "<landlord>", "", "", "", "", "", ""],
  "open_slots": 0,
  "triggers": 1,
  "period_kind": "month",
  "period_seconds": 0,
  "first_due_at": 1796083200,
  "hard_end": 1827619200,
  "refund_slot": 1,
  "max_per_run": 1000,
  "max_total": 12000,
  "max_occurrences": 12,
  "max_fee_per_run": 100,
  "o5_exempt": 0
}
```

## Operator notes

- **Order inside a block.** Transactions apply in order. The credit hook runs
  inside its transfer. The due sweep runs once, after the whole transaction
  loop, so a credit that lands in the block is available to that block's due
  run. A due run never sees a credit later in the same block.
- **Atomicity.** A payment run and the transaction that caused it commit
  together. A rejected transaction leaves no rule, no hold and no balance move
  behind. A due run is part of the block and is not a transaction.
- **Fees.** Every payment wire type is fee-bearing, including `remove` and
  `close`. The due run pays the normal network fee from the owner's free
  balance, not from held money. A fee over `max_fee_per_run` skips the run and
  retries.
- **The 16-rule cap.** A block runs at most 16 due rules. The rest are still due
  and run in later blocks. This bounds block work; it is not a lost payment.
- **State.** The rule book is part of the lifecycle state. Its root joins the
  meta hash only when the book is non-empty, so an empty book keeps the old
  hash. The book is persisted in `payment_rules_v1` and rebuilt from the
  snapshot on restart and replay.
- **Replay.** Replay restores the same rule text, config and counters, and runs
  the same checks. A replay that lacks Tau cannot re-run a clause; the state-hash
  invariant catches the divergence.
- **Mempool.** Payment transactions are gossiped on `tau/payments/1.0.0` and are
  bounded by the same message ceilings as rule offers. Admission validates the
  signed fields, the config, the clause envelope and the owner-before-submit
  rule; apply repeats every check.

## Limits

| Limit | Value |
|---|---|
| Parties per rule | 8, slot 0 fixed to the owner |
| Open slots | 7, slots 1 to 7 |
| Holds kept per rule | 16 lots |
| Clause size | 8,192 bytes |
| Rule lifetime | 5 years |
| Occurrences | 2³¹ − 1 |
| Amount | 2⁶³ − 1 base units |
| Due rules per block | 16 |
| Minimum `o41` lead | 1 hour |

## Wire reference

All five types carry `sender_pubkey`, `sequence_number`, `expiration_time`,
`expire_at_height`, `fee_limit` and `signature`.

| Type | Extra signed fields |
|---|---|
| `payment_install`, `payment_update` | `config`, `rule_text` |
| `payment_remove`, `payment_close` | `owner` |
| `payment_execute` | `owner`, `version`, `amount`, `open_keys`, `executor_data` |

The owner signs install, update and remove. Anyone signs execute and close; the
signer pays that transaction's fee.
