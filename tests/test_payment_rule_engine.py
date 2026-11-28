"""Apply-path tests for the Bounty 01 payment rule.

The host manager is covered by `test_payment_rules.py` and the clause shape by
`test_payment_rule_proof_native.py`. This file joins the two to the engine: the
five wire transactions go through `apply`, the fee is charged, the credit hook
runs inside a transfer, the due sweep runs after the tx loop, and the held
balance is really untouchable by an ordinary transfer.

The clause evaluator is scripted. A native interpreter would prove the same
host transitions and add nothing here; the real-engine proof is its own file.
"""
import hashlib
import itertools
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from py_ecc.bls import G2Basic

import tau_allocator as alloc
import tau_defs
import tau_journal as tj
import tau_proposal as tp
import tau_reconstruction as tr
from consensus import sender_policy
from consensus.engine import TauConsensusEngine
from consensus.governance import ConsensusLifecycleManager
from consensus.payment_rules import (
    TRIGGER_CREDIT,
    TRIGGER_DUE,
    TRIGGER_EXECUTE,
)
from consensus.state import TauStateSnapshot
from consensus.tx_signing import signing_message_bytes

HEIGHT = 20
EXPIRE = 9000000000
_TX_SEQ = itertools.count()


def _key(seed):
    return seed, G2Basic.SkToPk(seed).hex()


SK_ALICE, ALICE = _key(11111)
SK_BOB, BOB = _key(44444)
SK_CAROL, CAROL = _key(33333)
PROPOSER = "d4" * 48
OFFER_RULE = "always ( o5[t]:bv[24] = { #x000000 }:bv[24] )."

NOW = 1795737600          # 2026-11-27 00:00 UTC
DAY = 86400
HARD_END = NOW + 100000

# The clause is signed and screened like a real one. The evaluator is scripted,
# so its text only has to be a shape the host accepts: one always unit, inputs
# and outputs inside the payment map.
CLAUSE = (
    "always ("
    " ( i7[t]:bv[8] = { #x02 }:bv[8] ) "
    " ? ( o31[t]:bv[24] = { #x000014 }:bv[24] ) "
    " : ( ( i7[t]:bv[8] = { #x03 }:bv[8] ) "
    "     ? ( o31[t]:bv[24] = { #x000005 }:bv[24] ) "
    "     : ( o31[t]:bv[24] = { #x000000 }:bv[24] ) )"
    ")."
)


def _sign(tx, sk):
    tx["signature"] = G2Basic.Sign(
        sk, hashlib.sha256(signing_message_bytes(tx)).digest()
    ).hex()
    return tx


class _Session:
    """A permissive session: o5 allows, the fee is a flat value."""

    is_speculative = True

    def __init__(self, fee="10"):
        self.fee = fee
        self.allocation = None
        self.journal = None

    def ready(self, timeout=5.0):
        return True

    def apply_rule(self, rule_text, *, target=0, record=True, accumulate=True):
        return "ok"

    def evaluate(self, inputs, *, target=None, source="unknown", multi=False,
                 apply_rules_update=False, record=True):
        outputs = {
            tau_defs.USER_POLICY_STREAM_INDEX: "1",
            tau_defs.CONSENSUS_FEE_STREAM_INDEX: self.fee,
        }
        if multi:
            return outputs
        return "" if target is None else outputs.get(target, "")

    def last_receipt(self):
        return {"accepted": True, "outcome": "ACCEPTED_CHANGED"}

    def dispose(self):
        pass


class _PaymentEvaluator:
    """Scripted clause: 20 on a credit, 5 on an execute, 5 per due point.

    Every branch is guarded by the free balance, exactly as a real clause must
    be, so the install dry run's zero-balance samples are no-ops.
    """

    def validate(self, clause, timeout=None):
        return SimpleNamespace(ok=True, error="")

    def outputs(self, clause, inputs, timeout=None):
        trigger = int(inputs.get("i7", 0))
        amount = int(inputs.get("i1", 0))
        free = int(inputs.get("i2", 0))
        if trigger == 2 and amount >= 20:
            return {"o31": 20}
        if trigger == 3 and amount >= 5 and free >= 5:
            return {"o31": 5}
        if trigger == 1 and free >= 5:
            next_due = int(inputs["i5"]) + 3600
            if next_due <= HARD_END:
                return {"o31": 5, "o41": next_due}
            return {"o31": 5}
        return {}


class _HoldEvaluator(_PaymentEvaluator):
    """Every credit is held in full; nothing is paid out."""

    def outputs(self, clause, inputs, timeout=None):
        if int(inputs.get("i7", 0)) == 2:
            return {"o39": int(inputs.get("i1", 0))}
        return {}


class _CreditHoldDueEvaluator(_PaymentEvaluator):
    """Hold every credit, then a due run only when free reaches 1,000.

    The two triggers are deliberately coupled: the due run must see the hold
    that the credit created in the same block, or it judges the account rich.
    """

    def outputs(self, clause, inputs, timeout=None):
        trigger = int(inputs.get("i7", 0))
        if trigger == 2:
            return {"o39": int(inputs.get("i1", 0))}
        if trigger == 1 and int(inputs.get("i2", 0)) >= 1000:
            next_due = int(inputs["i5"]) + 3600
            out = {"o31": 1000}
            if next_due <= HARD_END:
                out["o41"] = next_due
            return out
        return {}


class _CompositionEvaluator(_PaymentEvaluator):
    """The criteria case: split, weekly allowance, partial draws, refund.

    Slot 1 is the refund party, slot 2 is savings. The credit splits 1,000 to
    savings and holds the rest. An execute can release at most 500 per period.
    The due run moves the schedule to the deadline, then pays the release back
    to the refund party and closes.
    """

    def __init__(self, deadline):
        self.deadline = deadline

    def outputs(self, clause, inputs, timeout=None):
        trigger = int(inputs.get("i7", 0))
        amount = int(inputs.get("i1", 0))
        released = int(inputs.get("i3", 0))
        now = int(inputs.get("i5", 0))
        paid_period = int(inputs.get("i9", 0))
        if trigger == 2:
            if amount >= 1000:
                return {"o32": 1000, "o39": amount - 1000}
            return {}
        if trigger == 3:
            if (amount <= 500 and paid_period + amount <= 500
                    and released >= amount):
                return {"o30": amount}
            return {}
        if trigger == 1:
            if now >= self.deadline:
                if released > 0:
                    return {"o31": released, "o38": 1}
                return {"o38": 1}
            return {"o41": self.deadline}
        return {}


def _lifecycle():
    return ConsensusLifecycleManager(active_validators=[ALICE])


def _proposal(lifecycle, session):
    plan = tr.plan_representation(candidate_rules=[OFFER_RULE])
    snapshot = alloc.DbMappingSnapshot()
    return tp.ProposalContext(
        session=session,
        journal=tj.Journal(authoritative=False),
        allocator=alloc.Allocator(snapshot, width=plan.width, label="proposal"),
        plan=plan, lifecycle=lifecycle,
    )


def _run(txs, lifecycle, balances, sequences, *, now=NOW, height=HEIGHT,
         fee="10"):
    session = _Session(fee=fee)
    proposal = _proposal(lifecycle, session)
    engine = TauConsensusEngine(state_store=MagicMock())
    with patch("tau_manager.tau_ready") as ready:
        ready.is_set.return_value = True
        result = engine.apply(
            TauStateSnapshot(b"hash", b"rules", {}),
            txs, now,
            target_balances=balances,
            target_sequences=sequences,
            target_lifecycle=lifecycle,
            parent_balances=dict(balances),
            parent_sequences=dict(sequences),
            proposer_pubkey=PROPOSER,
            block_height=height,
            proposal=proposal,
            session=session,
        )
    # The proposal owns the post-block lifecycle: the branch forks are adopted
    # into it, not into the object the caller passed.
    return proposal.lifecycle, result, session


def _tx(tx_type, sender, sk, seq, *, fee_limit="1000"):
    tx = {
        "tx_type": tx_type,
        "sender_pubkey": sender,
        "sequence_number": seq,
        "expiration_time": EXPIRE,
        "expire_at_height": 1000,
        "fee_limit": fee_limit,
        "tx_id": f"{tx_type}-{next(_TX_SEQ)}",
    }
    return _sign(tx, sk)


def _config(owner, parties, triggers, **over):
    raw = {
        "owner": owner,
        "parties": parties,
        "open_slots": 0,
        "triggers": triggers,
        "period_kind": "week",
        "period_seconds": 0,
        "first_due_at": 0,
        "hard_end": HARD_END,
        "refund_slot": 1,
        "max_per_run": 500,
        "max_total": 5000,
        "max_occurrences": 10,
        "max_fee_per_run": 100,
        "o5_exempt": 1 << 1,
    }
    raw.update(over)
    return raw


def _install(seq=0, **over):
    tx = _tx("payment_install", ALICE, SK_ALICE, seq)
    config = _config(
        ALICE, (ALICE, BOB, "", "", "", "", "", ""),
        TRIGGER_CREDIT | TRIGGER_EXECUTE)
    config.update(over)
    tx["config"] = config
    tx["rule_text"] = CLAUSE
    return _sign_mutated(tx, SK_ALICE)


def _sign_mutated(tx, sk):
    tx.pop("signature", None)
    return _sign(tx, sk)


def _install_for(owner, sk, parties, refund_slot, seq=0, **over):
    tx = _tx("payment_install", owner, sk, seq)
    config = _config(
        owner, parties,
        TRIGGER_CREDIT | TRIGGER_DUE | TRIGGER_EXECUTE)
    config.update(refund_slot=refund_slot)
    config.update(over)
    tx["config"] = config
    tx["rule_text"] = CLAUSE
    return _sign_mutated(tx, sk)


def _transfer(frm, to, amount, sk, seq):
    tx = _tx("user_tx", frm, sk, seq)
    tx["operations"] = {"1": [[frm, to, amount]]}
    return _sign_mutated(tx, sk)


def _execute(owner, version, amount, seq):
    tx = _tx("payment_execute", CAROL, SK_CAROL, seq)
    tx.update(owner=owner, version=version, amount=amount,
              open_keys={}, executor_data=[])
    return _sign_mutated(tx, SK_CAROL)


def _owner_tx(tx_type, owner, seq):
    tx = _tx(tx_type, owner, SK_ALICE, seq)
    tx["owner"] = owner
    return _sign_mutated(tx, SK_ALICE)


@pytest.fixture
def payment_pool():
    fake = _PaymentEvaluator()
    sender_policy.set_evaluator("payment", fake)
    try:
        yield fake
    finally:
        sender_policy.set_evaluator("payment", None)


def _balances():
    return {ALICE: 100000, BOB: 100000, CAROL: 100000}


def test_install_credit_execute_close(payment_pool):
    lifecycle = _lifecycle()
    balances = _balances()
    sequences = {}

    lifecycle, result, _ = _run([_install()], lifecycle, balances, sequences)
    assert result.accepted_transactions, result.receipts
    assert balances[ALICE] == 99990
    assert balances[PROPOSER] == 10
    rule = lifecycle.payment_rules.get(ALICE)
    assert rule is not None and rule.version == 1

    # The credit lands through an ordinary transfer, and the recipient's rule
    # runs inside that credit: 20 of the 100 goes back out to BOB.
    lifecycle, result, _ = _run(
        [_transfer(BOB, ALICE, 100, SK_BOB, 0)],
        lifecycle, balances, sequences, now=NOW + 1, height=HEIGHT + 1)
    assert result.accepted_transactions, result.receipts
    assert balances[ALICE] == 100070
    assert balances[BOB] == 99910
    assert balances[PROPOSER] == 20

    # Anyone can execute; the executor pays the normal fee.
    lifecycle, result, _ = _run(
        [_execute(ALICE, 1, 50, 0)],
        lifecycle, balances, sequences, now=NOW + 2, height=HEIGHT + 2)
    assert result.accepted_transactions, result.receipts
    assert balances[ALICE] == 100065
    assert balances[BOB] == 99915
    assert balances[CAROL] == 99990
    assert balances[PROPOSER] == 30

    # The permissionless close waits for hard_end.
    lifecycle, result, _ = _run(
        [_owner_tx("payment_close", ALICE, 1)],
        lifecycle, balances, sequences, now=NOW + 3, height=HEIGHT + 3)
    assert result.rejected_transactions, result.receipts
    assert lifecycle.payment_rules.get(ALICE) is not None

    lifecycle, result, _ = _run(
        [_owner_tx("payment_close", ALICE, 1)],
        lifecycle, balances, sequences, now=HARD_END + 1, height=HEIGHT + 4)
    assert result.accepted_transactions, result.receipts
    assert lifecycle.payment_rules.get(ALICE).closed
    assert balances[ALICE] == 100055
    assert balances[CAROL] == 99990
    assert balances[PROPOSER] == 40


def test_rule_reorg_branches_from_the_same_parent(payment_pool):
    sender_policy.set_evaluator("payment", _HoldEvaluator())
    lifecycle = _lifecycle()
    balances = {ALICE: 1000, BOB: 100000, CAROL: 100000}
    sequences = {}

    lifecycle, result, _ = _run(
        [_install(triggers=TRIGGER_CREDIT)], lifecycle, balances, sequences)
    assert result.accepted_transactions, result.receipts
    parent_balances = dict(balances)
    parent_sequences = dict(sequences)
    assert lifecycle.payment_rules.held_total(ALICE) == 0

    credit_tx = _transfer(BOB, ALICE, 100, SK_BOB, 0)
    after_credit, result, _ = _run(
        [credit_tx], lifecycle.fork(), dict(parent_balances),
        dict(parent_sequences), now=NOW + 1, height=HEIGHT + 1)
    assert result.accepted_transactions, result.receipts
    assert after_credit.payment_rules.held_total(ALICE) == 100

    # The other branch at the same height does not carry the credit.
    after_empty, result, _ = _run(
        [], lifecycle.fork(), dict(parent_balances), dict(parent_sequences),
        now=NOW + 1, height=HEIGHT + 1)
    assert after_empty.payment_rules.held_total(ALICE) == 0
    assert after_empty.payment_rules.get(ALICE).paid_total == 0

    # Replaying the credit on the parent gives the same hold and the same root.
    after_replay, result, _ = _run(
        [credit_tx], lifecycle.fork(), dict(parent_balances),
        dict(parent_sequences), now=NOW + 1, height=HEIGHT + 1)
    assert result.accepted_transactions, result.receipts
    assert after_replay.payment_rules.held_total(ALICE) == 100
    assert after_replay.payment_rules.root() == after_credit.payment_rules.root()


def test_held_balance_blocks_a_transfer_and_remove_refunds(payment_pool):
    sender_policy.set_evaluator("payment", _HoldEvaluator())
    lifecycle = _lifecycle()
    balances = {ALICE: 1000, BOB: 100000, CAROL: 100000}
    sequences = {}

    lifecycle, result, _ = _run(
        [_install(triggers=TRIGGER_CREDIT)], lifecycle, balances, sequences)
    assert result.accepted_transactions, result.receipts
    assert balances[ALICE] == 990

    lifecycle, result, _ = _run(
        [_transfer(BOB, ALICE, 100, SK_BOB, 0)],
        lifecycle, balances, sequences, now=NOW + 1, height=HEIGHT + 1)
    assert result.accepted_transactions, result.receipts
    assert balances[ALICE] == 1090
    book = lifecycle.payment_rules
    assert book.held_total(ALICE) == 100
    assert balances[BOB] == 99890

    # 1,000 is under the account balance but over the free balance: the held
    # 100 is not spendable, so the transfer is rejected.
    lifecycle, result, _ = _run(
        [_transfer(ALICE, BOB, 1000, SK_ALICE, 1)],
        lifecycle, balances, sequences, now=NOW + 2, height=HEIGHT + 2)
    assert result.rejected_transactions
    assert any("insufficient free" in log
               for receipt in result.receipts.values()
               for log in receipt.get("logs", []))
    assert balances[ALICE] == 1090

    lifecycle, result, _ = _run(
        [_owner_tx("payment_remove", ALICE, 1)],
        lifecycle, balances, sequences, now=NOW + 3, height=HEIGHT + 3)
    assert result.accepted_transactions, result.receipts
    assert lifecycle.payment_rules.get(ALICE) is None
    assert balances[ALICE] == 980
    assert balances[BOB] == 99990
    assert balances[PROPOSER] == 30


def test_due_sweep_pays_after_the_loop(payment_pool):
    lifecycle = _lifecycle()
    balances = {ALICE: 1000, BOB: 100000, CAROL: 100000}
    sequences = {}

    lifecycle, result, _ = _run(
        [_install(triggers=TRIGGER_CREDIT | TRIGGER_DUE,
                  first_due_at=NOW + 50)],
        lifecycle, balances, sequences)
    assert result.accepted_transactions, result.receipts
    rule = lifecycle.payment_rules.get(ALICE)
    assert rule.next_due == NOW + 50

    lifecycle, result, _ = _run(
        [], lifecycle, balances, sequences, now=NOW + 60, height=HEIGHT + 1)
    assert result.accepted_transactions == []
    assert balances[ALICE] == 975
    assert balances[BOB] == 100005
    assert balances[PROPOSER] == 20
    rule = lifecycle.payment_rules.get(ALICE)
    assert rule.next_due == NOW + 60 + 3600
    assert rule.occurrences == 1

    # A second block before the new due point moves nothing.
    lifecycle, result, _ = _run(
        [], lifecycle, balances, sequences, now=NOW + 60 + 100,
        height=HEIGHT + 2)
    assert balances[ALICE] == 975
    assert lifecycle.payment_rules.get(ALICE).occurrences == 1


def test_due_sweep_sees_a_credit_hold_from_the_same_block(payment_pool):
    """The sweep must read the adopted rule book, not the pre-block one."""
    sender_policy.set_evaluator("payment", _CreditHoldDueEvaluator())
    lifecycle = _lifecycle()
    balances = {ALICE: 1000, BOB: 100000, CAROL: 100000}
    sequences = {}

    lifecycle, result, _ = _run(
        [_install(triggers=TRIGGER_CREDIT | TRIGGER_DUE,
                  first_due_at=NOW + 50, max_per_run=2000)],
        lifecycle, balances, sequences)
    assert result.accepted_transactions, result.receipts
    assert balances[ALICE] == 990

    # The credit holds its whole 100, so the block-end due run sees free 990,
    # not the 1,090 chain balance. The due clause writes no payment, the host
    # moves next_due one period out and charges the 10 due fee from free.
    lifecycle, result, _ = _run(
        [_transfer(BOB, ALICE, 100, SK_BOB, 0)],
        lifecycle, balances, sequences, now=NOW + 60, height=HEIGHT + 1)
    assert result.accepted_transactions, result.receipts
    assert balances[ALICE] == 1080
    assert balances[BOB] == 99890
    assert balances[PROPOSER] == 30
    rule = lifecycle.payment_rules.get(ALICE)
    assert [lot.amount for lot in rule.holds] == [100]
    assert rule.paid_total == 0
    assert rule.occurrences == 0
    # The next weekly anchor is past hard_end, so the host clamps it.
    assert rule.next_due == HARD_END


def test_composition_split_allowance_refund():
    """The #34 criteria case, through apply: split, allowance, refund."""
    deadline = NOW + 21 * DAY
    hard_end = deadline + DAY
    sender_policy.set_evaluator("payment", _CompositionEvaluator(deadline))
    lifecycle = _lifecycle()
    balances = {ALICE: 100000, BOB: 1000, CAROL: 100000}
    sequences = {}
    parties = (BOB, ALICE, CAROL, "", "", "", "", "")

    lifecycle, result, _ = _run(
        [_install_for(BOB, SK_BOB, parties, 1, first_due_at=NOW + 50,
                      hard_end=hard_end, max_per_run=5000, max_total=10000,
                      max_occurrences=20)],
        lifecycle, balances, sequences)
    assert result.accepted_transactions, result.receipts
    assert balances[BOB] == 990

    # One credit, one fee. 1,000 is split to Carol's savings slot and 4,000
    # is held for Bob. Bob cannot spend the held part.
    lifecycle, result, _ = _run(
        [_transfer(ALICE, BOB, 5000, SK_ALICE, 0)],
        lifecycle, balances, sequences, now=NOW + 1, height=HEIGHT + 1)
    assert result.accepted_transactions, result.receipts
    assert balances[BOB] == 4990
    assert balances[CAROL] == 101000
    book = lifecycle.payment_rules
    assert book.held_total(BOB) == 4000

    # The first due run moves the schedule to the deadline and charges 10.
    lifecycle, result, _ = _run(
        [], lifecycle, balances, sequences,
        now=NOW + 50, height=HEIGHT + 2)
    rule = lifecycle.payment_rules.get(BOB)
    assert rule.next_due == deadline
    assert balances[BOB] == 4980

    # Bob draws 500, 500 and 200 in three periods. The clause enforces the
    # weekly allowance; the host only counts.
    for index, (amount, at) in enumerate((
            (500, NOW + 3 * DAY),
            (500, NOW + 10 * DAY),
            (200, NOW + 17 * DAY))):
        lifecycle, result, _ = _run(
            [_execute(BOB, 1, amount, index)],
            lifecycle, balances, sequences,
            now=at, height=HEIGHT + 3 + index)
        assert result.accepted_transactions, result.receipts
        assert lifecycle.payment_rules.held_total(BOB) == (3500, 3000, 2800)[index]
        assert lifecycle.payment_rules.get(BOB).paid_total >= amount

    assert lifecycle.payment_rules.held_total(BOB) == 2800

    # Alice is offline. The node's deadline run pays her 2,800 and closes.
    lifecycle, result, _ = _run(
        [], lifecycle, balances, sequences,
        now=deadline, height=HEIGHT + 6)
    rule = lifecycle.payment_rules.get(BOB)
    assert rule.closed
    assert lifecycle.payment_rules.held_total(BOB) == 0
    assert balances[BOB] == 2170
    assert balances[ALICE] == 97790
    assert balances[CAROL] == 100970
    assert balances[PROPOSER] == 70
    assert rule.paid_total == 5000
    assert rule.occurrences == 5
