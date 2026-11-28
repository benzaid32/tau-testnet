"""Host-state tests for the Bounty 01 payment rule.

These tests run without the real Tau engine. The clause evaluator is a fake
that returns the outputs the clause would produce. The point is the host side:
the slot map, the held lots, the counters, the caps, o5, the close and the
state root.

The grant walkthrough is the design's 5,000 case:
    credit 5,000 -> hold
    draw 500, 500, 200
    final due run refunds 3,800 and closes.
"""
import json

import pytest

from consensus.payment_rules import (
    HoldLot,
    PaymentConfig,
    PaymentRuleError,
    PaymentRuleLifecycleManager,
    PERIOD_MONTH,
    PERIOD_SECONDS,
    TRIGGER_CREDIT,
    TRIGGER_DUE,
    TRIGGER_EXECUTE,
)

OWNER = "aa" * 48
ALICE = "bb" * 48
ARTIST = "cc" * 48
EXECUTOR = "dd" * 48
FUNDER = "ee" * 48
OTHER = "ff" * 48

INSTALL = 1795737600      # 2026-11-27 00:00 UTC
START = 1796083200        # 2026-12-01 00:00 UTC
WEEK = 604800
DEADLINE = 1798675200     # 2026-12-31 00:00 UTC
HARD_END = DEADLINE + 23 * 3600 + 59 * 60  # 2026-12-31 23:59 UTC
DAY = 86400

CREDIT_ROUTE = (
    "always ("
    " ( i7[t]:bv[8] = { #x02 }:bv[8] ) "
    " ? ( o31[t]:bv[24] = (i1[t]:bv[24] / { #x000005 }:bv[24]) ) "
    " : ( o31[t]:bv[24] = { #x000000 }:bv[24] )"
    ")."
)

CREDIT_HOLD = (
    "always ("
    " ( i7[t]:bv[8] = { #x02 }:bv[8] ) "
    " ? ( o39[t]:bv[24] = i1[t]:bv[24] ) "
    " : ( o39[t]:bv[24] = { #x000000 }:bv[24] )"
    ")."
)

EXECUTE_DRAW = (
    "always ("
    " ( i7[t]:bv[8] = { #x03 }:bv[8] ) "
    " ? ( o30[t]:bv[24] = i1[t]:bv[24] ) "
    " : ( o30[t]:bv[24] = { #x000000 }:bv[24] )"
    ")."
)

OPEN_PAY = (
    "always ("
    " ( i7[t]:bv[8] = { #x03 }:bv[8] ) "
    " ? ( o31[t]:bv[24] = i1[t]:bv[24] ) "
    " : ( o31[t]:bv[24] = { #x000000 }:bv[24] )"
    ")."
)

GRANT = (
    "always ("
    " ( i7[t]:bv[8] = { #x02 }:bv[8] ) "
    " ? ( ( o39[t]:bv[24] = i1[t]:bv[24] ) "
    "     && ( o40[t]:bv[64] = { #x0000000000000000 }:bv[64] ) ) "
    " : ( ( ( i7[t]:bv[8] = { #x03 }:bv[8] ) "
    "       && ( i1[t]:bv[24] <= { #x0001f4 }:bv[24] ) ) "
    "     ? ( o30[t]:bv[24] = i1[t]:bv[24] ) "
    "     : ( o30[t]:bv[24] = { #x000000 }:bv[24] ) )"
    ")."
)

HOLD_AND_DRAW = (
    "always ("
    " ( i7[t]:bv[8] = { #x02 }:bv[8] ) "
    " ? ( ( o39[t]:bv[24] = i1[t]:bv[24] ) "
    "     && ( o40[t]:bv[64] = { #x000000006b0e0e64 }:bv[64] ) ) "
    " : ( ( i7[t]:bv[8] = { #x03 }:bv[8] ) "
    "     ? ( o30[t]:bv[24] = i1[t]:bv[24] ) "
    "     : ( o30[t]:bv[24] = { #x000000 }:bv[24] ) )"
    ")."
)

MEMORY_AND_HOLD = (
    "always ("
    " ( i7[t]:bv[8] = { #x02 }:bv[8] ) "
    " ? ( ( o39[t]:bv[24] = i1[t]:bv[24] ) "
    "     && ( o42[t]:bv[24] = { #x000007 }:bv[24] ) ) "
    " : ( ( o39[t]:bv[24] = { #x000000 }:bv[24] ) "
    "     && ( o42[t]:bv[24] = { #x000000 }:bv[24] ) )"
    ")."
)


def make_config(**over):
    base = dict(
        owner=OWNER,
        parties=(OWNER, ALICE, ARTIST, "", "", "", "", ""),
        open_slots=0,
        triggers=TRIGGER_CREDIT | TRIGGER_DUE | TRIGGER_EXECUTE,
        period_kind=PERIOD_SECONDS,
        period_seconds=WEEK,
        first_due_at=START,
        hard_end=HARD_END,
        refund_slot=1,
        max_per_run=5000,
        max_total=5000,
        max_occurrences=10,
        max_fee_per_run=100,
        o5_exempt=1 << 1,
    )
    base.update(over)
    return PaymentConfig(**base)


def allow(_party, _amount):
    return True


def block(_party, _amount):
    return False


def eval_route(_clause, inputs):
    if int(inputs["i7"]) != 2:
        return {"o31": 0}
    return {"o31": int(inputs["i1"]) // 5}


def eval_hold(_clause, inputs):
    if int(inputs["i7"]) != 2:
        return {"o39": 0}
    return {"o39": int(inputs["i1"])}


def eval_hold_one(_clause, inputs):
    return {"o39": 1}


def eval_route_both(_clause, inputs):
    amount = int(inputs["i1"])
    if int(inputs["i7"]) == 2:
        return {"o31": amount // 5}
    return {"o31": amount}


def eval_open_pay(_clause, inputs):
    return {"o31": int(inputs["i1"])}


def eval_draw(_clause, inputs):
    if int(inputs["i7"]) != 3:
        return {"o30": 0}
    return {"o30": int(inputs["i1"])}


def eval_grant(_clause, inputs):
    trigger = int(inputs["i7"])
    amount = int(inputs["i1"])
    now = int(inputs["i5"])
    paid = int(inputs["i9"])
    released = int(inputs["i3"])
    if trigger == 2:
        return {"o39": amount, "o40": 0}
    if trigger == 3:
        out = {}
        if now >= START and amount <= 500 and paid + amount <= 500:
            out["o30"] = amount
        if now >= DEADLINE:
            out["o31"] = released
            out["o38"] = 1
        return out
    if trigger == 1:
        if now >= DEADLINE:
            return {"o31": released, "o38": 1}
        if now >= DEADLINE - 2 * DAY:
            return {"o41": DEADLINE}
        return {}
    return {}


def eval_hold_and_draw(_clause, inputs):
    trigger = int(inputs["i7"])
    amount = int(inputs["i1"])
    if trigger == 2:
        return {"o39": amount, "o40": START + 100}
    if trigger == 3:
        return {"o30": amount}
    return {}


def eval_memory_hold(_clause, inputs):
    trigger = int(inputs["i7"])
    amount = int(inputs["i1"])
    if trigger == 2:
        return {"o39": amount, "o42": 7}
    if trigger == 3:
        return {"o30": amount, "o42": 7}
    return {"o42": 7}


def install(manager, config, clause, evaluate):
    return manager.install(config, clause, now=INSTALL, height=1)


def credit(manager, evaluate, amount, *, now=START, free=0):
    return manager.run(
        OWNER, 2, amount=amount, sender=FUNDER, now=now, height=10,
        free_balance=free, evaluate=evaluate, o5=allow,
    )


def execute(manager, evaluate, amount, *, now=START + DAY, free=0, o5=allow,
            expected_version=None):
    return manager.run(
        OWNER, 3, amount=amount, executor=EXECUTOR, now=now, height=11,
        free_balance=free, evaluate=evaluate, o5=o5,
        expected_version=expected_version,
    )


def due(manager, evaluate, *, now, free=0, fee=0):
    return manager.run(
        OWNER, 1, amount=0, now=now, height=12,
        free_balance=free, evaluate=evaluate, o5=allow, fee=fee,
    )


def held(manager):
    return sum(lot.amount for lot in manager.get(OWNER).holds)


def test_route_101_at_20_percent_gives_20_and_81_one_fee():
    manager = PaymentRuleLifecycleManager()
    install(manager, make_config(), CREDIT_ROUTE, eval_route)
    result = credit(manager, eval_route, 101)
    assert result.payments == (result.payments[0],)
    assert result.payments[0].slot == 1
    assert result.payments[0].party == ALICE
    assert result.payments[0].amount == 20
    assert result.free_delta == 81
    assert result.paid_this_period == 20
    assert result.paid_total == 20
    assert result.occurrences == 1
    assert result.hold_added == 0
    assert held(manager) == 0


def test_routed_share_never_triggers_another_route():
    manager = PaymentRuleLifecycleManager()
    install(manager, make_config(), CREDIT_ROUTE, eval_route)
    result = credit(manager, eval_route, 101)
    assert len(result.payments) == 1
    assert result.payments[0].amount == 20
    assert result.occurrences == 1
    assert result.paid_total == 20


def test_route_and_royalty_on_one_credit():
    manager = PaymentRuleLifecycleManager()
    config = make_config(max_per_run=5000)

    def evaluate(_clause, inputs):
        if int(inputs["i7"]) != 2:
            return {}
        amount = int(inputs["i1"])
        return {"o31": amount // 5, "o32": amount // 20}

    clause = (
        "always ("
        " ( i7[t]:bv[8] = { #x02 }:bv[8] ) "
        " ? ( ( o31[t]:bv[24] = (i1[t]:bv[24] / { #x000005 }:bv[24]) ) "
        "     && ( o32[t]:bv[24] = (i1[t]:bv[24] / { #x000014 }:bv[24]) ) ) "
        " : ( ( o31[t]:bv[24] = { #x000000 }:bv[24] ) "
        "     && ( o32[t]:bv[24] = { #x000000 }:bv[24] ) )"
        ")."
    )
    install(manager, config, clause, evaluate)
    result = credit(manager, evaluate, 101)
    assert [(leg.slot, leg.amount) for leg in result.payments] == [(1, 20), (2, 5)]
    assert result.free_delta == 76
    assert result.paid_total == 25


def test_rule_output_creates_a_held_balance_and_hold_is_not_spend():
    manager = PaymentRuleLifecycleManager()
    config = make_config(max_total=0)
    install(manager, config, CREDIT_HOLD, eval_hold)
    result = credit(manager, eval_hold, 5000)
    assert result.hold_added == 5000
    assert result.hold_release_at == 0
    assert result.free_delta == 0
    assert result.paid_total == 0
    assert result.occurrences == 0
    assert held(manager) == 5000


def test_grant_walkthrough():
    manager = PaymentRuleLifecycleManager()
    install(manager, make_config(), GRANT, eval_grant)
    free = 0

    first = credit(manager, eval_grant, 5000)
    free += first.free_delta
    assert first.hold_added == 5000
    assert held(manager) == 5000
    assert free == 0

    first_due = due(manager, eval_grant, now=START, free=free)
    assert first_due.next_due == START + WEEK
    assert first_due.is_noop is False

    draw1 = execute(manager, eval_grant, 500, now=START + DAY, free=free)
    free += draw1.free_delta
    assert draw1.owner_release == 500
    assert draw1.free_delta == 500
    assert draw1.paid_this_period == 500
    assert draw1.occurrences == 1
    assert held(manager) == 4500
    assert free == 500

    second = execute(manager, eval_grant, 500, now=START + 2 * DAY, free=free)
    assert second.is_noop is True
    assert manager.get(OWNER).paid_this_period == 500
    assert held(manager) == 4500

    week2 = execute(manager, eval_grant, 500, now=START + 7 * DAY, free=free)
    free += week2.free_delta
    due_week2 = due(manager, eval_grant, now=START + 7 * DAY, free=free)
    assert week2.paid_this_period == 500
    assert week2.paid_total == 1000
    assert week2.occurrences == 2
    assert due_week2.next_due == START + 14 * DAY
    assert held(manager) == 4000
    assert free == 1000

    week3 = execute(manager, eval_grant, 200, now=START + 14 * DAY, free=free)
    free += week3.free_delta
    due_week3 = due(manager, eval_grant, now=START + 14 * DAY, free=free)
    assert week3.paid_total == 1200
    assert week3.occurrences == 3
    assert due_week3.next_due == START + 21 * DAY
    assert held(manager) == 3800
    assert free == 1200

    due_week4 = due(manager, eval_grant, now=START + 21 * DAY, free=free)
    assert due_week4.next_due == START + 28 * DAY

    pre_deadline = due(manager, eval_grant, now=DEADLINE - 2 * DAY, free=free)
    assert pre_deadline.next_due == DEADLINE
    assert held(manager) == 3800

    final = due(manager, eval_grant, now=DEADLINE, free=free)
    free += final.free_delta
    assert final.close is True
    assert final.payments[0].slot == 1
    assert final.payments[0].party == ALICE
    assert final.payments[0].amount == 3800
    assert final.refund == 0
    assert final.free_delta == 0
    assert final.paid_total == 5000
    assert final.occurrences == 4
    assert held(manager) == 0
    assert manager.get(OWNER).closed is True
    assert free == 1200


def test_locked_hold_cannot_pay_and_released_hold_can():
    manager = PaymentRuleLifecycleManager()
    install(manager, make_config(), HOLD_AND_DRAW, eval_hold_and_draw)
    credit(manager, eval_hold_and_draw, 1000)
    assert held(manager) == 1000

    with pytest.raises(PaymentRuleError) as err:
        execute(manager, eval_hold_and_draw, 1000, now=START + 50)
    assert err.value.reason == "source_short"
    assert held(manager) == 1000

    ready = execute(manager, eval_hold_and_draw, 1000, now=START + 100)
    assert ready.owner_release == 1000
    assert ready.free_delta == 1000
    assert ready.held_used == 1000
    assert held(manager) == 0


def test_hold_lot_limit_is_sixteen():
    manager = PaymentRuleLifecycleManager()
    config = make_config(max_total=1000, max_per_run=1000, max_occurrences=1000)
    install(manager, config, CREDIT_HOLD, eval_hold)
    for _ in range(16):
        execute(manager, eval_hold_one, 1, now=START + DAY, free=1000)

    with pytest.raises(PaymentRuleError) as err:
        execute(manager, eval_hold_one, 1, now=START + DAY, free=1000)
    assert err.value.reason == "hold_lot_limit"


def test_occurrence_limit():
    manager = PaymentRuleLifecycleManager()
    config = make_config(max_occurrences=1)
    install(manager, config, EXECUTE_DRAW, eval_draw)
    first = execute(manager, eval_draw, 10, now=START + DAY, free=100)
    assert first.occurrences == 1
    with pytest.raises(PaymentRuleError) as err:
        execute(manager, eval_draw, 10, now=START + 2 * DAY, free=100)
    assert err.value.reason == "max_occurrences"


def test_per_run_and_total_caps():
    manager = PaymentRuleLifecycleManager()
    config = make_config(max_per_run=100, max_total=100)
    install(manager, config, EXECUTE_DRAW, eval_draw)
    with pytest.raises(PaymentRuleError) as err:
        execute(manager, eval_draw, 101, now=START + DAY, free=1000)
    assert err.value.reason == "max_per_run"

    manager2 = PaymentRuleLifecycleManager()
    install(manager2, make_config(max_per_run=1000, max_total=100), EXECUTE_DRAW, eval_draw)
    execute(manager2, eval_draw, 60, now=START + DAY, free=1000)
    with pytest.raises(PaymentRuleError) as err:
        execute(manager2, eval_draw, 50, now=START + 2 * DAY, free=1000)
    assert err.value.reason == "max_total"


def test_update_refused_while_held():
    manager = PaymentRuleLifecycleManager()
    install(manager, make_config(), CREDIT_HOLD, eval_hold)
    credit(manager, eval_hold, 500)
    with pytest.raises(PaymentRuleError) as err:
        manager.update(OWNER, make_config(), CREDIT_HOLD, now=START + DAY, height=2)
    assert err.value.reason == "rule_has_hold"


def test_update_after_hold_zero_keeps_memory_and_counters():
    manager = PaymentRuleLifecycleManager()
    install(manager, make_config(), MEMORY_AND_HOLD, eval_memory_hold)
    credit(manager, eval_memory_hold, 500)
    due(manager, eval_memory_hold, now=START)
    drained = execute(manager, eval_memory_hold, 500, now=START + DAY, free=0)
    assert drained.owner_release == 500
    assert held(manager) == 0
    assert manager.get(OWNER).memory == (7, 0, 0, 0)
    updated = manager.update(
        OWNER, make_config(), MEMORY_AND_HOLD, now=START + 2 * DAY, height=3,
    )
    assert updated.version == 2
    assert updated.memory == (7, 0, 0, 0)
    assert updated.paid_this_period == 500
    assert updated.paid_total == 500
    assert updated.occurrences == 1
    assert updated.holds == []


def test_execute_pins_the_rule_version():
    manager = PaymentRuleLifecycleManager()
    install(manager, make_config(), CREDIT_ROUTE, eval_route)
    updated = manager.update(
        OWNER, make_config(), CREDIT_ROUTE, now=START + DAY, height=2,
    )
    assert updated.version == 2
    with pytest.raises(PaymentRuleError) as err:
        execute(
            manager, eval_route_both, 50, now=START + 2 * DAY, free=100,
            expected_version=1,
        )
    assert err.value.reason == "stale_version"
    paid = execute(
        manager, eval_route_both, 50, now=START + 2 * DAY, free=100,
        expected_version=2,
    )
    assert paid.payments[0].slot == 1
    assert paid.payments[0].amount == 50
    assert paid.free_delta == -50


def test_update_cannot_change_the_refund_party():
    manager = PaymentRuleLifecycleManager()
    install(manager, make_config(), CREDIT_HOLD, eval_hold)
    other = make_config(parties=(OWNER, OTHER, ARTIST, "", "", "", "", ""))
    with pytest.raises(PaymentRuleError) as err:
        manager.update(OWNER, other, CREDIT_HOLD, now=START + DAY, height=2)
    assert err.value.reason == "refund_party_locked"


def test_remove_refunds_the_held_balance():
    manager = PaymentRuleLifecycleManager()
    install(manager, make_config(), CREDIT_HOLD, eval_hold)
    credit(manager, eval_hold, 500)
    result = manager.remove(OWNER, now=START + DAY, height=2, o5=allow)
    assert result.removed is True
    assert result.refund == 500
    assert result.refund_party == ALICE
    assert result.free_delta == 0
    assert manager.get(OWNER) is None


def test_hard_end_close_refunds_the_rest():
    manager = PaymentRuleLifecycleManager()
    install(manager, make_config(), CREDIT_HOLD, eval_hold)
    credit(manager, eval_hold, 500)
    result = manager.close(OWNER, now=HARD_END, height=2, o5=allow)
    assert result.refund == 500
    assert result.refund_party == ALICE
    assert result.close is True
    assert manager.get(OWNER).closed is True
    assert held(manager) == 0


def test_o5_blocks_execute_but_not_the_credit_split():
    manager = PaymentRuleLifecycleManager()
    config = make_config(o5_exempt=0)
    install(manager, config, CREDIT_ROUTE, eval_route_both)
    credited = manager.run(
        OWNER, 2, amount=101, sender=FUNDER, now=START, height=1,
        free_balance=0, evaluate=eval_route_both, o5=block,
    )
    assert credited.payments[0].amount == 20

    with pytest.raises(PaymentRuleError) as err:
        execute(manager, eval_route_both, 20, now=START + DAY, free=100, o5=block)
    assert err.value.reason == "o5_blocked"
    assert manager.get(OWNER).paid_total == 20


def test_open_slot_needs_an_executor_key():
    manager = PaymentRuleLifecycleManager()
    config = make_config(
        parties=(OWNER, "", ARTIST, "", "", "", "", ""),
        open_slots=1 << 1,
        refund_slot=0,
        triggers=TRIGGER_EXECUTE,
        first_due_at=0,
        o5_exempt=0,
    )
    install(manager, config, OPEN_PAY, eval_open_pay)

    with pytest.raises(PaymentRuleError) as err:
        manager.run(
            OWNER, 3, amount=10, executor=EXECUTOR, now=START + DAY, height=1,
            free_balance=100, evaluate=eval_open_pay, o5=allow,
        )
    assert err.value.reason == "party_missing"

    paid = manager.run(
        OWNER, 3, amount=10, executor=EXECUTOR, open_keys={1: OTHER},
        now=START + DAY, height=1, free_balance=100, evaluate=eval_open_pay,
        o5=allow,
    )
    assert paid.payments[0].party == OTHER

    with pytest.raises(PaymentRuleError) as err:
        manager.run(
            OWNER, 3, amount=10, executor=EXECUTOR, open_keys={0: OTHER},
            now=START + DAY, height=1, free_balance=100, evaluate=eval_open_pay,
            o5=allow,
        )
    assert err.value.reason == "open_slot_not_open"


def test_snapshot_preserves_holds_and_root():
    manager = PaymentRuleLifecycleManager()
    install(manager, make_config(), CREDIT_HOLD, eval_hold)
    credit(manager, eval_hold, 500)
    root = manager.root()
    snapshot = manager.snapshot()
    execute(manager, eval_draw, 100, now=START + DAY, free=0)
    assert manager.root() != root
    manager.restore(snapshot)
    assert manager.root() == root
    assert held(manager) == 500


def test_rule_replay_reorg_snapshot():
    manager = PaymentRuleLifecycleManager()
    install(manager, make_config(), CREDIT_HOLD, eval_hold)
    credit(manager, eval_hold, 500)
    root = manager.root()
    payload = json.loads(json.dumps(manager.snapshot_payload()))

    replayed = PaymentRuleLifecycleManager()
    replayed.restore_payload(payload)
    assert replayed.root() == root
    assert held(replayed) == 500
    assert replayed.get(OWNER).clause == manager.get(OWNER).clause

    parent = PaymentRuleLifecycleManager()
    parent.restore_payload([])
    assert parent.root() == ""
    assert parent.get(OWNER) is None
    assert parent.is_empty()

    parent.restore_payload(payload)
    assert parent.root() == root
    assert held(parent) == 500


def test_payload_round_trip_restores_root_holds_and_clause():
    manager = PaymentRuleLifecycleManager()
    install(manager, make_config(), CREDIT_HOLD, eval_hold)
    credit(manager, eval_hold, 500)
    payload = json.loads(json.dumps(manager.snapshot_payload()))
    restored = PaymentRuleLifecycleManager()
    restored.restore_payload(payload)
    assert restored.root() == manager.root()
    rule = restored.get(OWNER)
    assert rule.clause == manager.get(OWNER).clause
    assert rule.holds == manager.get(OWNER).holds
    assert rule.installed_at == INSTALL
    assert held(restored) == 500


def test_payload_rejects_a_wrong_clause_hash():
    manager = PaymentRuleLifecycleManager()
    install(manager, make_config(), CREDIT_HOLD, eval_hold)
    payload = manager.snapshot_payload()
    payload[0]["rule_hash"] = "00" * 32
    with pytest.raises(PaymentRuleError) as err:
        PaymentRuleLifecycleManager().restore_payload(payload)
    assert err.value.reason == "state_invalid"


def test_root_is_deterministic_and_empty_when_no_rules():
    manager = PaymentRuleLifecycleManager()
    assert manager.root() == ""
    install(manager, make_config(), CREDIT_HOLD, eval_hold)
    first = manager.root()
    other = PaymentRuleLifecycleManager(manager.snapshot())
    assert other.root() == first
    assert first != ""


def test_due_owners_are_ordered_and_skip_closed():
    manager = PaymentRuleLifecycleManager()
    install(manager, make_config(), CREDIT_HOLD, eval_hold)
    second = make_config(
        owner=OTHER,
        parties=(OTHER, ALICE, ARTIST, "", "", "", "", ""),
        first_due_at=START - WEEK,
    )
    manager.install(second, CREDIT_HOLD, now=INSTALL, height=1)
    owners = manager.due_owners(START)
    assert owners == [OTHER, OWNER]
    manager.close(OTHER, now=HARD_END, height=2, o5=allow)
    assert manager.due_owners(START) == [OWNER]


def test_due_fee_cap_and_free_only():
    manager = PaymentRuleLifecycleManager()
    config = make_config(max_fee_per_run=10)
    install(manager, config, CREDIT_HOLD, eval_hold)
    credit(manager, eval_hold, 500)
    with pytest.raises(PaymentRuleError) as err:
        due(manager, eval_hold, now=START, free=100, fee=11)
    assert err.value.reason == "fee_over_cap"
    with pytest.raises(PaymentRuleError) as err:
        due(manager, eval_hold, now=START, free=5, fee=10)
    assert err.value.reason == "fee_short"


def test_monthly_on_31st_runs_last_day_of_shorter_month():
    jan31 = 1801353600   # 2027-01-31 00:00 UTC
    feb28 = 1803772800   # 2027-02-28 00:00 UTC
    mar31 = 1806451200   # 2027-03-31 00:00 UTC
    manager = PaymentRuleLifecycleManager()
    config = make_config(
        period_kind=PERIOD_MONTH,
        period_seconds=0,
        first_due_at=jan31,
        hard_end=mar31 + 30 * DAY,
    )
    install(manager, config, CREDIT_HOLD, eval_hold)
    first = due(manager, eval_hold, now=jan31, free=1000)
    assert first.next_due == feb28
    second = due(manager, eval_hold, now=feb28, free=1000)
    assert second.next_due == mar31
