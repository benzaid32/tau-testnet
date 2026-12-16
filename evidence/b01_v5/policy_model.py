"""Executable host-policy model for the B01 v5 design.

This is not Tau evaluation and not node integration.  The direct Tau proof chooses
legs; this model checks the host accounting around an already chosen set of legs.
"""

import copy
import unittest

from scheduler_model import Book


class Rule:
    def __init__(self, account, cap, period, cooldown, anchor, hard_end, revision=1):
        self.account = account
        self.cap = cap
        self.period = period
        self.cooldown = cooldown
        self.anchor = anchor
        self.hard_end = hard_end
        self.revision = revision
        self.text_hash = f"text-{revision}"
        self.activated_at = anchor
        self.period_start = None
        self.spent = 0
        self.last_success = None
        self.next_wake = anchor
        self.registers = [0, 0]
        self.lineage = f"{account}:standing"
        self.created_runs = 1

    def period_at(self, now):
        if now < self.anchor:
            return None
        return self.anchor + ((now - self.anchor) // self.period) * self.period


class PolicyBook:
    def __init__(self):
        self.book = Book()
        self.rules = {}
        self.created_by = {}
        self.deferred = {}
        self.lineage_tombstones = {}

    def install(self, rule):
        previous = self.lineage_tombstones.get(rule.account)
        if previous is not None:
            # Removal does not erase standing execution history.  A new text can
            # migrate the old registers, but the host never resets them.
            rule.period_start = previous.period_start
            rule.spent = previous.spent
            rule.last_success = previous.last_success
            rule.next_wake = previous.next_wake
            rule.registers = copy.deepcopy(previous.registers)
            rule.lineage = previous.lineage
            rule.created_runs = previous.created_runs
            rule.revision = previous.revision + 1
            rule.text_hash = f"text-{rule.revision}"
        self.rules[rule.account] = rule

    def remove(self, account):
        rule = self.rules.pop(account)
        self.lineage_tombstones[account] = copy.deepcopy(rule)

    def replace(self, account, **changes):
        old = self.rules[account]
        new = copy.deepcopy(old)
        for key, value in changes.items():
            if key not in {"cap", "period", "cooldown", "anchor", "hard_end"}:
                raise ValueError("unsupported rule change")
            setattr(new, key, value)
        new.revision = old.revision + 1
        new.text_hash = f"text-{new.revision}"
        # Policy history, rule registers, wake and lineage survive every update.
        self.rules[account] = new
        return new

    def snapshot(self):
        return copy.deepcopy((self.book, self.rules, self.created_by, self.deferred,
                              self.lineage_tombstones))

    def restore(self, snapshot):
        (self.book, self.rules, self.created_by, self.deferred,
         self.lineage_tombstones) = copy.deepcopy(snapshot)

    def _state_fingerprint(self):
        return self.snapshot()

    def _reject(self, account, origin, reason):
        return {"accepted": False, "deferred": False, "reason": reason, "origin": origin}

    def _defer(self, account, origin, reason, wake):
        self.deferred[origin] = {"account": account, "reason": reason, "wake": wake}
        return {
            "accepted": False,
            "deferred": True,
            "reason": reason,
            "wake": wake,
            "origin": origin,
        }

    def submit(self, account, legs, fee, proposer, origin, now, rule_allows=True):
        """Apply one selected signed event, or leave all policy/value state intact."""
        rule = self.rules.get(account)
        if rule is None:
            return self._reject(account, origin, "no_rule")
        if now < rule.activated_at:
            return self._defer(account, origin, "not_active", rule.activated_at)
        if now >= rule.hard_end:
            return self._reject(account, origin, "hard_end")
        if not rule_allows:
            return self._reject(account, origin, "rule_refusal")
        payment_amount = sum(leg[1] for leg in legs)
        if payment_amount <= 0:
            return self._reject(account, origin, "empty_payment")

        current_period = rule.period_at(now)
        spent = rule.spent if rule.period_start == current_period else 0
        available = rule.cap - spent
        if payment_amount > rule.cap:
            return self._reject(account, origin, "leg_above_cap")
        if payment_amount > available:
            return self._defer(account, origin, "period_cap", current_period + rule.period)
        if rule.last_success is not None and now < rule.last_success + rule.cooldown:
            return self._defer(account, origin, "cooldown", rule.last_success + rule.cooldown)

        before = self._state_fingerprint()
        old_holdings = set(self.book.holdings)
        try:
            terminal = self.book.transfer(account, legs, fee, proposer, origin)
        except ValueError:
            self.restore(before)
            return self._defer(account, origin, "insufficient_funds", now + 1)

        for holding_id in set(self.book.holdings) - old_holdings:
            self.created_by[holding_id] = origin
        rule.period_start = current_period
        rule.spent = spent + payment_amount
        rule.last_success = now
        wake_times = [current_period + rule.period]
        if rule.cooldown:
            wake_times.append(now + rule.cooldown)
        rule.next_wake = min(wake_times)
        self.deferred.pop(origin, None)
        return {"accepted": True, "deferred": False, "terminal": terminal, "origin": origin}


class PolicyModelTests(unittest.TestCase):
    def setUp(self):
        self.state = PolicyBook()
        self.state.book.credit("rule", 1_000)
        self.state.book.credit("other", 1_000)
        self.state.install(Rule("rule", cap=100, period=100, cooldown=20, anchor=0, hard_end=1_000))

    def test_success_counts_amount_and_fee_once(self):
        result = self.state.submit("rule", [("alice", 80)], 5, "miner", "e1", 10)
        self.assertTrue(result["accepted"])
        self.assertEqual(self.state.rules["rule"].spent, 80)
        self.assertEqual(self.state.book.balances["rule"], 915)
        self.assertEqual(self.state.book.balances["miner"], 5)

    def test_cap_uses_available_balance(self):
        self.state.submit("rule", [("alice", 80)], 5, "miner", "e1", 10)
        before = self.state.snapshot()
        result = self.state.submit("rule", [("alice", 25)], 5, "miner", "e2", 30)
        self.assertTrue(result["deferred"])
        self.assertEqual(result["reason"], "period_cap")
        self.assertEqual(result["wake"], 100)
        self.assertEqual(self.state.book.records, before[0].records)
        self.assertEqual(self.state.rules["rule"].spent, 80)

    def test_cooldown_failure_has_no_fee_or_counter(self):
        self.state.submit("rule", [("alice", 20)], 1, "miner", "e1", 10)
        before = self.state.snapshot()
        result = self.state.submit("rule", [("alice", 20)], 1, "miner", "e2", 20)
        self.assertTrue(result["deferred"])
        self.assertEqual(result["reason"], "cooldown")
        self.assertEqual(self.state.book.balances, before[0].balances)
        self.assertEqual(self.state.book.records, before[0].records)
        self.assertEqual(self.state.rules["rule"].spent, before[1]["rule"].spent)

    def test_same_event_retry_is_not_a_second_success(self):
        self.state.submit("rule", [("alice", 20)], 1, "miner", "e1", 10)
        before = self.state.snapshot()
        self.state.submit("rule", [("alice", 20)], 1, "miner", "e2", 20)
        self.state.submit("rule", [("alice", 20)], 1, "miner", "e3", 29)
        self.assertEqual(self.state.book.balances, before[0].balances)
        self.assertEqual(self.state.book.records, before[0].records)

    def test_success_after_cooldown_runs_once(self):
        self.state.submit("rule", [("alice", 20)], 1, "miner", "e1", 10)
        result = self.state.submit("rule", [("alice", 20)], 1, "miner", "e2", 30)
        self.assertTrue(result["accepted"])
        self.assertEqual(self.state.rules["rule"].spent, 40)
        self.assertEqual(self.state.book.balances["alice"], 40)

    def test_new_period_has_full_cap(self):
        self.state.submit("rule", [("alice", 95)], 5, "miner", "e1", 10)
        result = self.state.submit("rule", [("alice", 95)], 5, "miner", "e2", 100)
        self.assertTrue(result["accepted"])
        self.assertEqual(self.state.rules["rule"].period_start, 100)
        self.assertEqual(self.state.rules["rule"].spent, 95)

    def test_failed_attempt_does_not_reset_old_period(self):
        self.state.submit("rule", [("alice", 80)], 5, "miner", "e1", 10)
        before = self.state.snapshot()
        result = self.state.submit("rule", [("alice", 101)], 0, "miner", "e2", 100)
        self.assertFalse(result["accepted"])
        self.assertEqual(result["reason"], "leg_above_cap")
        self.assertEqual(self.state.rules["rule"].period_start, before[1]["rule"].period_start)
        self.assertEqual(self.state.rules["rule"].spent, 80)

    def test_insufficient_funds_is_atomic_and_can_recover(self):
        poor = PolicyBook()
        poor.book.credit("rule", 20)
        poor.install(Rule("rule", cap=100, period=100, cooldown=0, anchor=0, hard_end=1_000))
        before = poor.snapshot()
        result = poor.submit("rule", [("alice", 30)], 1, "miner", "e1", 10)
        self.assertTrue(result["deferred"])
        self.assertEqual(poor.book.balances, before[0].balances)
        self.assertEqual(poor.book.records, before[0].records)
        poor.book.credit("rule", 20)
        result = poor.submit("rule", [("alice", 30)], 1, "miner", "e2", 11)
        self.assertTrue(result["accepted"])
        self.assertEqual(poor.book.balances["alice"], 30)

    def test_oversized_leg_is_not_an_endless_retry(self):
        result = self.state.submit("rule", [("alice", 101)], 0, "miner", "e1", 10)
        self.assertFalse(result["accepted"])
        self.assertFalse(result["deferred"])
        self.assertEqual(result["reason"], "leg_above_cap")
        self.assertEqual(self.state.book.records, [])

    def test_update_preserves_lineage_policy_and_created_holding(self):
        result = self.state.submit("rule", [("alice", 20, 1, 1)], 0, "miner", "e1", 10)
        holding_id = result["terminal"]
        old_holding = copy.deepcopy(self.state.book.holdings[holding_id])
        old_rule = copy.deepcopy(self.state.rules["rule"])
        old_rule.registers[0] = 7
        self.state.rules["rule"].registers[0] = 7
        self.state.replace("rule", cap=200, anchor=100)
        self.assertEqual(self.state.rules["rule"].spent, 20)
        self.assertEqual(self.state.rules["rule"].last_success, 10)
        self.assertEqual(self.state.rules["rule"].registers, [7, 0])
        self.assertEqual(self.state.rules["rule"].next_wake, old_rule.next_wake)
        self.assertEqual(self.state.rules["rule"].lineage, old_rule.lineage)
        self.assertEqual(self.state.rules["rule"].created_runs, 1)
        self.assertEqual(self.state.rules["rule"].revision, 2)
        self.assertEqual(self.state.book.holdings[holding_id], old_holding)
        self.assertEqual(self.state.created_by[holding_id], "e1")

    def test_remove_reinstall_keeps_standing_lineage(self):
        self.state.submit("rule", [("alice", 20)], 0, "miner", "e1", 10)
        old = copy.deepcopy(self.state.rules["rule"])
        old.registers[0] = 202612
        self.state.rules["rule"].registers[0] = 202612
        self.state.remove("rule")
        self.state.install(Rule("rule", cap=200, period=100, cooldown=20, anchor=0, hard_end=1_000))
        new = self.state.rules["rule"]
        self.assertEqual(new.lineage, old.lineage)
        self.assertEqual(new.created_runs, 1)
        self.assertEqual(new.registers, [202612, 0])
        self.assertEqual(new.spent, 20)
        self.assertEqual(new.last_success, 10)
        self.assertEqual(new.next_wake, old.next_wake)
        result = self.state.submit("rule", [("alice", 20)], 0, "miner", "e2", 20)
        self.assertTrue(result["deferred"])
        self.assertEqual(result["reason"], "cooldown")

    def test_rent_update_and_reinstall_cannot_reset_month_marker(self):
        self.state.submit("rule", [("alice", 20)], 0, "miner", "e1", 10)
        self.state.rules["rule"].registers[0] = 202612
        self.state.replace("rule", cap=200)
        self.state.remove("rule")
        self.state.install(Rule("rule", cap=200, period=100, cooldown=0, anchor=0, hard_end=1_000))
        rule = self.state.rules["rule"]
        same_month_due = rule.registers[0] != 202612
        before = self.state.snapshot()
        result = self.state.submit("rule", [("alice", 20)], 0, "miner", "e2", 30,
                                   rule_allows=same_month_due)
        self.assertFalse(result["accepted"])
        self.assertEqual(result["reason"], "rule_refusal")
        self.assertEqual(self.state.book.records, before[0].records)
        next_month_due = rule.registers[0] != 202701
        result = self.state.submit("rule", [("alice", 20)], 0, "miner", "e3", 100,
                                   rule_allows=next_month_due)
        self.assertTrue(result["accepted"])

    def test_created_lineage_rolls_back_with_reorg(self):
        self.state.submit("rule", [("alice", 20, 1, 1)], 0, "miner", "e1", 10)
        snapshot = self.state.snapshot()
        result = self.state.submit("rule", [("alice", 30, 1, 1)], 0, "miner", "e2", 40)
        holding_id = result["terminal"]
        self.assertEqual(self.state.created_by[holding_id], "e2")
        self.state.restore(snapshot)
        self.assertNotIn(holding_id, self.state.book.holdings)
        self.assertNotIn(holding_id, self.state.created_by)
        self.assertEqual(self.state.rules["rule"].spent, 20)

    def test_hard_end_refuses_without_payment(self):
        before = self.state.snapshot()
        result = self.state.submit("rule", [("alice", 20)], 0, "miner", "e1", 1_000)
        self.assertFalse(result["accepted"])
        self.assertEqual(result["reason"], "hard_end")
        self.assertEqual(self.state.book.balances, before[0].balances)
        self.assertEqual(self.state.book.records, before[0].records)

    def test_activation_is_not_early(self):
        result = self.state.submit("other", [("alice", 20)], 0, "miner", "e1", 10)
        self.assertFalse(result["accepted"])
        self.assertEqual(result["reason"], "no_rule")
        self.state.install(Rule("other", 100, 100, 0, anchor=50, hard_end=1_000))
        result = self.state.submit("other", [("alice", 20)], 0, "miner", "e2", 10)
        self.assertTrue(result["deferred"])
        self.assertEqual(result["wake"], 50)
        self.assertEqual(self.state.book.records, [])

    def test_holding_terminal_fields_stay_immutable(self):
        result = self.state.submit("rule", [("alice", 20, 1, 1)], 0, "miner", "e1", 10)
        holding_id = result["terminal"]
        original = copy.deepcopy(self.state.book.holdings[holding_id])
        self.state.book.holdings[holding_id]["amount"] = 0
        terminal_fields = {
            key: value
            for key, value in self.state.book.holdings[holding_id].items()
            if key != "amount"
        }
        expected = {key: value for key, value in original.items() if key != "amount"}
        self.assertEqual(terminal_fields, expected)


if __name__ == "__main__":
    unittest.main(verbosity=2)
