"""Small host-accounting model for the B01 v5 design.

This is not node integration evidence. It checks value conservation, terminal
sweep ordering and the public balance/fee examples.
"""

import copy
import hashlib
import json
import unittest


class Book:
    def __init__(self):
        self.balances = {}
        self.holdings = {}
        self.terminal_cursor = None
        self.records = []

    def credit(self, account, amount):
        self.balances[account] = self.balances.get(account, 0) + amount

    def debit(self, account, amount):
        if amount > self.balances.get(account, 0):
            raise ValueError("insufficient free balance")
        self.balances[account] -= amount

    def transfer(self, sender, legs, fee, proposer, origin):
        if sum(leg[1] for leg in legs) < 0:
            raise ValueError("negative total")
        before = copy.deepcopy((self.balances, self.holdings, self.records))
        terminal = []
        try:
            self.debit(sender, sum(leg[1] for leg in legs) + fee)
            for index, leg in enumerate(legs):
                recipient, amount = leg[:2]
                kind, slot = leg[2:] if len(leg) == 4 else (0, 0)
                if len(leg) not in (2, 4) or kind not in (0, 1):
                    raise ValueError("invalid leg")
                if amount <= 0:
                    raise ValueError("nonpositive leg")
                if kind == 0:
                    if slot != 0:
                        raise ValueError("pay leg has a slot")
                    self.credit(recipient, amount)
                else:
                    holding_id = f"{origin}:holding:{index}"
                    self.create_holding(holding_id, recipient, sender, amount, slot, recipient)
                    terminal.append(holding_id)
            self.credit(proposer, fee)
        except Exception:
            self.balances, self.holdings, self.records = before
            raise
        self.records.append({"origin": origin, "sender": sender, "proposer": proposer,
                             "fee": fee, "legs": legs})
        if len(terminal) == 1:
            return terminal[0]
        return terminal or None

    def create_holding(self, holding_id, owner, payer, amount, terminal_at, terminal_recipient):
        if holding_id in self.holdings:
            raise ValueError("duplicate holding")
        if terminal_at <= 0:
            raise ValueError("invalid terminal")
        self.holdings[holding_id] = {
            "owner": owner, "payer": payer, "amount": amount,
            "terminal_at": terminal_at, "terminal_recipient": terminal_recipient,
        }

    def draw(self, holding_id, recipient, amount, now):
        holding = self.holdings[holding_id]
        if now >= holding["terminal_at"] or amount > holding["amount"] or amount <= 0:
            raise ValueError("refused draw")
        before = copy.deepcopy((self.balances, self.holdings, self.records))
        try:
            holding["amount"] -= amount
            self.credit(recipient, amount)
        except Exception:
            self.balances, self.holdings, self.records = before
            raise
        self.records.append({"origin": "request", "holding": holding_id,
                             "owner": holding["owner"], "recipient": recipient,
                             "amount": amount, "fee": 0})

    def terminal_sweep(self, now, limit=32):
        eligible = sorted(
            (key, holding) for key, holding in self.holdings.items()
            if holding["terminal_at"] <= now
        )
        keys = [key for key, _ in eligible]
        if self.terminal_cursor in keys:
            start = keys.index(self.terminal_cursor) + 1
            eligible = eligible[start:] + eligible[:start]
        elif self.terminal_cursor is not None:
            later = [item for item in eligible if item[0] > self.terminal_cursor]
            earlier = [item for item in eligible if item[0] <= self.terminal_cursor]
            eligible = later + earlier
        selected = eligible[:limit]
        for key, holding in selected:
            amount = holding["amount"]
            recipient = holding["terminal_recipient"]
            self.credit(recipient, amount)
            del self.holdings[key]
            self.terminal_cursor = key
            self.records.append({"origin": "terminal", "holding": key,
                                 "recipient": recipient, "amount": amount, "fee": 0})
        return len(selected)

    def digest(self):
        state = {"balances": self.balances, "holdings": self.holdings,
                 "terminal_cursor": self.terminal_cursor, "records": self.records}
        raw = json.dumps(state, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(raw).hexdigest()


class ModelTests(unittest.TestCase):
    def test_three_way_split_one_fee(self):
        book = Book()
        book.credit("sender", 1000)
        book.transfer("sender", [("A", 20), ("B", 30), ("C", 50)], 7, "miner", "arrival")
        self.assertEqual(book.balances["sender"], 893)
        self.assertEqual((book.balances["A"], book.balances["B"], book.balances["C"]), (20, 30, 50))
        self.assertEqual(book.balances["miner"], 7)

    def test_invalid_leg_is_atomic(self):
        book = Book()
        book.credit("sender", 1000)
        with self.assertRaises(ValueError):
            book.transfer("sender", [("A", 20), ("B", 0)], 7, "miner", "arrival")
        self.assertEqual(book.balances, {"sender": 1000})
        self.assertEqual(book.records, [])

    def test_composition_and_offline_terminal(self):
        book = Book()
        book.credit("customer", 2000)
        book.credit("alice", 0)
        book.transfer("customer", [("alice", 800)], 3, "miner", "arrival-net")
        book.create_holding("h0", "alice", "customer", 200, 30, "alice")
        book.debit("customer", 200)
        for week in (7, 14, 21):
            book.draw("h0", "alice", 50, week)
        self.assertEqual(book.holdings["h0"]["amount"], 50)
        book.balances["alice"] = 0  # No free balance and both wallets offline.
        self.assertEqual(book.terminal_sweep(30), 1)
        self.assertEqual(book.balances["alice"], 50)
        self.assertNotIn("h0", book.holdings)
        self.assertEqual(book.records[-1]["fee"], 0)
        self.assertEqual(book.terminal_sweep(30), 0)

    def test_two_payers_keep_their_own_returns(self):
        book = Book()
        book.create_holding("a", "owner", "alice", 40, 90, "alice")
        book.create_holding("c", "owner", "carol", 60, 90, "carol")
        book.terminal_sweep(90)
        self.assertEqual(book.balances, {"alice": 40, "carol": 60})

    def test_terminal_fairness_and_snapshot_restore(self):
        book = Book()
        for n in range(40):
            book.create_holding(f"h{n:02}", "owner", "payer", 1, 10, f"r{n:02}")
        self.assertEqual(book.terminal_sweep(10), 32)
        snapshot = copy.deepcopy(book)
        self.assertEqual(book.terminal_sweep(10), 8)
        self.assertEqual(len(book.holdings), 0)
        restored = copy.deepcopy(snapshot)
        self.assertEqual(restored.terminal_sweep(10), 8)
        self.assertEqual(restored.digest(), book.digest())


def make_trace():
    book = Book()
    book.credit("customer", 2000)
    book.credit("alice", 0)
    book.transfer("customer", [("alice", 800)], 3, "miner", "arrival-net")
    book.debit("customer", 200)
    book.create_holding("h0", "alice", "customer", 200, 30, "alice")
    trace = [{"event": "arrival+created", "balances": dict(book.balances),
              "holding": copy.deepcopy(book.holdings["h0"]), "fee": 3}]
    for week in (7, 14, 21):
        book.draw("h0", "alice", 50, week)
        trace.append({"event": "request", "week": week, "amount": 50,
                      "remaining": book.holdings["h0"]["amount"], "rule_fee": 0})
    book.balances["alice"] = 0
    book.terminal_sweep(30)
    trace.append({"event": "automatic-terminal", "returned": 50, "fee": 0,
                  "balances": dict(book.balances), "open_holdings": len(book.holdings)})
    return {"note": "Host accounting model only, not node integration", "trace": trace,
            "state_digest": book.digest()}


if __name__ == "__main__":
    with open("b01_v5/host_model_trace.json", "w", encoding="utf-8") as handle:
        json.dump(make_trace(), handle, indent=2)
    unittest.main()
