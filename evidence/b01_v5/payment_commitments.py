"""Canonical payment records, state roots and payee proofs for the B01 model.

This is host-model evidence only.  It does not claim a node header implementation.
"""

import copy
import hashlib
import json
import random
import unittest

from policy_model import PolicyBook, Rule
from scheduler_model import Book


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def digest(domain, value):
    return hashlib.sha256(domain.encode() + b"\0" + canonical(value)).hexdigest()


def payment_state_root(state):
    """Commit to live payment state, not to the append-only record history."""
    book = state.book if isinstance(state, PolicyBook) else state
    body = {
        "balances": book.balances,
        "holdings": book.holdings,
        "terminal_cursor": book.terminal_cursor,
    }
    if isinstance(state, PolicyBook):
        body.update({
            "rules": {key: value.__dict__ for key, value in state.rules.items()},
            "created_by": state.created_by,
            "deferred": state.deferred,
            "lineage_tombstones": {
                key: value.__dict__ for key, value in state.lineage_tombstones.items()
            },
        })
    return digest("tau-payment-state-v1", body)


def _change(changes, account, available=0, held=0):
    entry = changes.setdefault(account, {"available": 0, "held": 0})
    entry["available"] += available
    entry["held"] += held


def canonical_record(height, record, index):
    """Convert an actual model delta into the canonical record committed by a block."""
    changes = {}
    origin = record["origin"]
    if "legs" in record:
        kind = "transfer"
        total = sum(leg[1] for leg in record["legs"]) + record["fee"]
        _change(changes, record["sender"], available=-total)
        _change(changes, record["proposer"], available=record["fee"])
        for leg in record["legs"]:
            recipient, amount = leg[:2]
            leg_kind = leg[2] if len(leg) == 4 else 0
            _change(changes, recipient, available=amount if leg_kind == 0 else 0,
                    held=amount if leg_kind == 1 else 0)
        holding = None
    elif origin == "terminal":
        kind = "terminal"
        holding = record["holding"]
        _change(changes, record["recipient"], available=record["amount"], held=-record["amount"])
    elif origin == "request":
        kind = "request"
        holding = record["holding"]
        _change(changes, record["owner"], held=-record["amount"])
        _change(changes, record["recipient"], available=record["amount"])
    else:
        raise ValueError("unknown payment record")
    body = {
        "height": height,
        "index": index,
        "kind": kind,
        "origin": origin,
        "holding": holding,
        "changes": changes,
    }
    body["record_id"] = digest("tau-payment-record-v1", body)
    return body


def block_records(height, records):
    return [canonical_record(height, record, index) for index, record in enumerate(records)]


def _payee_leaves(records):
    payees = {}
    for record in records:
        for account, delta in record["changes"].items():
            leaf = payees.setdefault(account, {
                "account": account,
                "available_delta": 0,
                "holding_delta": 0,
                "record_ids": [],
            })
            leaf["available_delta"] += delta["available"]
            leaf["holding_delta"] += delta["held"]
            leaf["record_ids"].append(record["record_id"])
    return [payees[key] for key in sorted(payees)]


def _node(left, right):
    return hashlib.sha256(b"tau-payment-payee-node-v1\0" + bytes.fromhex(left) + bytes.fromhex(right)).hexdigest()


def payee_tree(records):
    leaves = _payee_leaves(records)
    hashes = [digest("tau-payment-payee-leaf-v1", leaf) for leaf in leaves]
    if not hashes:
        return [], {}, hashlib.sha256(b"tau-payment-empty-payees-v1").hexdigest()
    levels = [hashes]
    while len(levels[-1]) > 1:
        row = levels[-1]
        if len(row) % 2:
            row = row + [row[-1]]
        levels.append([_node(row[i], row[i + 1]) for i in range(0, len(row), 2)])
    proofs = {}
    for index, leaf in enumerate(leaves):
        position = index
        path = []
        for level in levels[:-1]:
            row = level if len(level) % 2 == 0 else level + [level[-1]]
            sibling = position ^ 1
            path.append({"hash": row[sibling], "side": "right" if sibling > position else "left"})
            position //= 2
        proofs[leaf["account"]] = {"leaf": leaf, "path": path}
    return leaves, proofs, levels[-1][0]


def verify_payee(proof, root):
    value = digest("tau-payment-payee-leaf-v1", proof["leaf"])
    for step in proof["path"]:
        if step["side"] == "left":
            value = _node(step["hash"], value)
        else:
            value = _node(value, step["hash"])
    return value == root


def block_commitment(height, previous_state_root, state_root, records):
    leaves, proofs, payee_root = payee_tree(records)
    header = {
        "height": height,
        "previous_payment_state_root": previous_state_root,
        "payment_state_root": state_root,
        "payment_record_ids": [record["record_id"] for record in records],
        "payment_payee_root": payee_root,
    }
    header["payment_commitment"] = digest("tau-payment-block-v1", header)
    return header, proofs


class CommitmentTests(unittest.TestCase):
    def test_split_has_actual_deltas_and_conserves_value(self):
        book = Book()
        book.credit("sender", 1_000)
        book.transfer("sender", [("A", 20), ("B", 30), ("C", 50)], 7, "miner", "tx1")
        records = block_records(10, book.records)
        changes = records[0]["changes"]
        self.assertEqual(changes["sender"], {"available": -107, "held": 0})
        self.assertEqual(changes["A"], {"available": 20, "held": 0})
        self.assertEqual(changes["miner"], {"available": 7, "held": 0})
        self.assertEqual(sum(v["available"] + v["held"] for v in changes.values()), 0)

    def test_holding_create_draw_and_return_net_to_zero(self):
        book = Book()
        book.credit("sender", 100)
        holding = book.transfer("sender", [("alice", 40, 1, 30)], 0, "miner", "tx1")
        book.draw(holding, "alice", 15, 10)
        book.terminal_sweep(30)
        records = block_records(10, book.records)
        _, proofs, _ = payee_tree(records)
        self.assertEqual(proofs["alice"]["leaf"]["available_delta"], 40)
        self.assertEqual(proofs["alice"]["leaf"]["holding_delta"], 0)
        self.assertEqual(proofs["sender"]["leaf"]["available_delta"], -40)
        for record in records:
            self.assertEqual(sum(v["available"] + v["held"] for v in record["changes"].values()), 0)

    def test_draw_to_another_recipient_debits_the_holding_owner(self):
        book = Book()
        book.credit("sender", 100)
        holding = book.transfer("sender", [("alice", 40, 1, 30)], 0, "miner", "tx1")
        book.draw(holding, "bob", 15, 10)
        records = block_records(10, book.records)
        changes = records[1]["changes"]
        self.assertEqual(changes["alice"], {"available": 0, "held": -15})
        self.assertEqual(changes["bob"], {"available": 15, "held": 0})
        self.assertEqual(sum(v["available"] + v["held"] for v in changes.values()), 0)

    def test_every_payee_has_a_verifiable_proof(self):
        book = Book()
        book.credit("sender", 1_000)
        book.transfer("sender", [("A", 20), ("B", 30), ("C", 50)], 7, "miner", "tx1")
        records = block_records(10, book.records)
        header, proofs = block_commitment(10, "old", "new", records)
        self.assertEqual(set(proofs), {"sender", "A", "B", "C", "miner"})
        for proof in proofs.values():
            self.assertTrue(verify_payee(proof, header["payment_payee_root"]))

    def test_tampered_payee_delta_fails_proof(self):
        book = Book()
        book.credit("sender", 100)
        book.transfer("sender", [("alice", 20)], 1, "miner", "tx1")
        records = block_records(10, book.records)
        header, proofs = block_commitment(10, "old", "new", records)
        proof = copy.deepcopy(proofs["alice"])
        proof["leaf"]["available_delta"] = 21
        self.assertFalse(verify_payee(proof, header["payment_payee_root"]))

    def test_same_origin_records_have_unique_ids(self):
        book = Book()
        book.credit("sender", 100)
        book.transfer("sender", [("alice", 10)], 0, "miner", "same")
        book.transfer("sender", [("alice", 10)], 0, "miner", "same")
        records = block_records(10, book.records)
        self.assertNotEqual(records[0]["record_id"], records[1]["record_id"])

    def test_state_root_ignores_history_but_commits_live_state(self):
        book = Book()
        book.credit("sender", 100)
        before = payment_state_root(book)
        book.transfer("sender", [("alice", 10)], 0, "miner", "tx1")
        after = payment_state_root(book)
        self.assertNotEqual(before, after)
        history_only = copy.deepcopy(book)
        history_only.records = []
        self.assertEqual(payment_state_root(history_only), after)

    def test_reorg_restore_recovers_exact_root_and_created_lineage(self):
        state = PolicyBook()
        state.book.credit("rule", 100)
        state.install(Rule("rule", 100, 100, 0, 0, 1_000))
        result = state.submit("rule", [("alice", 20, 1, 30)], 0, "miner", "e1", 10)
        snapshot = state.snapshot()
        root = payment_state_root(state)
        state.submit("rule", [("alice", 20, 1, 40)], 0, "miner", "e2", 11)
        self.assertNotEqual(payment_state_root(state), root)
        state.restore(snapshot)
        self.assertEqual(payment_state_root(state), root)
        self.assertEqual(set(state.created_by), {result["terminal"]})

    def test_refused_policy_event_creates_no_record_or_root_change(self):
        state = PolicyBook()
        state.book.credit("rule", 100)
        state.install(Rule("rule", 100, 100, 0, 0, 1_000))
        root = payment_state_root(state)
        result = state.submit("rule", [("alice", 101)], 0, "miner", "bad", 10)
        self.assertFalse(result["accepted"])
        self.assertEqual(payment_state_root(state), root)
        header, proofs = block_commitment(10, root, root, block_records(10, state.book.records))
        self.assertEqual(proofs, {})
        self.assertEqual(header["payment_record_ids"], [])

    def test_10000_deterministic_split_cases_conserve_value(self):
        rng = random.Random(0)
        for index in range(10_000):
            gross = rng.randint(1, 16_777_215)
            bps = rng.randint(0, 9_999)
            fee = rng.randint(0, 25)
            share = gross * bps // 10_000
            residual = gross - share
            book = Book()
            book.credit("sender", gross + fee)
            legs = []
            if share:
                legs.append(("artist", share))
            if residual:
                legs.append(("shop", residual))
            book.transfer("sender", legs, fee, "miner", f"property-{index}")
            record = block_records(1, book.records)[0]
            changes = record["changes"]
            self.assertEqual(share + residual, gross)
            self.assertEqual(sum(v["available"] + v["held"] for v in changes.values()), 0)
            self.assertEqual(book.balances["sender"], 0)
            self.assertEqual(book.balances["miner"], fee)

    def test_header_binds_previous_and_new_state(self):
        book = Book()
        book.credit("sender", 100)
        book.transfer("sender", [("alice", 10)], 0, "miner", "tx1")
        records = block_records(10, book.records)
        first, _ = block_commitment(10, "old", "new", records)
        second, _ = block_commitment(10, "other", "new", records)
        self.assertNotEqual(first["payment_commitment"], second["payment_commitment"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
