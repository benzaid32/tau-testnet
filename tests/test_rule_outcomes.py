"""Rule transactions carry their apply outcome to storage and status.

Issue #42's second check: a confirmed rule transaction must say whether the
revision was taken and which ``spec_revision`` it produced, without re-running
the engine. The outcome is written with the block that confirmed it, keyed to
the block's tx id so a status lookup finds it.
"""
import json
import types

import pytest

import db
import block as block_module
import tau_authority
from bls_keys import pubkey_hex
from consensus import sender_policy
from consensus.engine import _shared_rule_outcome
from commands import gettxstatus
from tau_rules_view import RulesViewUnavailable, canonical_spec_at

import test_clause_registration as reg


@pytest.fixture(autouse=True)
def _reset_policies():
    for pool in ("apply", "admission"):
        sender_policy.set_evaluator(pool, None)
    yield
    for pool in ("apply", "admission"):
        sender_policy.set_evaluator(pool, None)


@pytest.fixture()
def container():
    return types.SimpleNamespace(db=db)


def _status(container, tx_hash):
    response = json.loads(gettxstatus.execute(f"gettxstatus {tx_hash}", container))
    assert response["status"] == "ok", response
    return response["data"]


def _set_head(block_hash, number):
    db.set_chain_state_value("canonical_head_hash", block_hash)
    db.set_chain_state_value("canonical_head_number", str(number))


def _commit(block, rule_outcomes):
    db.commit_prepared_block(
        execution_id=f"outcomes-{block.block_hash}",
        tip=block.block_hash,
        parent=block.header.previous_hash,
        journal_entries=[],
        expected_journal_seq=0,
        allocation_delta={},
        expected_epoch=db.shrink_mapping_epoch(),
        journal_head=None,
        allocator_digest="0:test",
        plan_id="test-plan",
        plan_json="{}",
        block=block,
        rule_outcomes=rule_outcomes,
    )
    _set_head(block.block_hash, block.header.block_number)


def test_shared_outcome_names_the_revision_the_engine_took():
    receipt = {
        "outcome": "ACCEPTED_CHANGED", "accepted": True, "changed": True,
        "spec_revision_before": 7, "spec_revision_after": 8,
        "outputs": {"o26": "7"},
    }
    outcome = _shared_rule_outcome("always ( o26[t]:bv[24] = { 7 }:bv[24] ).", receipt)
    assert outcome["path"] == "shared"
    assert outcome["revision_taken"] is True
    assert outcome["spec_revision_before"] == 7
    assert outcome["spec_revision_after"] == 8
    assert outcome["spec_revision"] == 8
    assert outcome["rule_sha256"] == _sha(
        "always ( o26[t]:bv[24] = { 7 }:bv[24] )."
    )


def test_a_no_rule_chain_reads_the_baseline_not_an_error(monkeypatch):
    block = {"block_hash": "ab" * 32, "header": {"block_number": 3}}
    monkeypatch.setattr(
        db, "committed_journal_snapshot",
        lambda height=None: {
            "head": block, "head_hash": block["block_hash"],
            "target_block": block, "entries": [],
            "latest_commit": {"journal_head": None}, "latest_height": 3,
        },
    )
    view = canonical_spec_at()
    assert view["height"] == 3
    assert view["spec_revision"] == 0
    assert view["text"] == tau_authority.program_baseline().strip()


def test_a_height_before_the_first_rule_is_the_baseline(monkeypatch):
    block = {"block_hash": "12" * 32, "header": {"block_number": 3}}
    monkeypatch.setattr(
        db, "committed_journal_snapshot",
        lambda height=None: {
            "head": block, "head_hash": block["block_hash"],
            "target_block": block, "entries": [],
            "latest_commit": {"journal_head": "34" * 32}, "latest_height": 5,
            "first_journal_height": 5,
        },
    )
    view = canonical_spec_at(3)
    assert view["height"] == 3
    assert view["spec_revision"] == 0
    assert view["text"] == tau_authority.program_baseline().strip()


def test_a_lost_journal_with_a_named_head_is_unavailable(monkeypatch):
    block = {"block_hash": "cd" * 32, "header": {"block_number": 3}}
    monkeypatch.setattr(
        db, "committed_journal_snapshot",
        lambda height=None: {
            "head": block, "head_hash": block["block_hash"],
            "target_block": block, "entries": [],
            "latest_commit": {"journal_head": "ee" * 32}, "latest_height": 3,
        },
    )
    with pytest.raises(RulesViewUnavailable, match="missing entries"):
        canonical_spec_at()


def test_an_unavailable_owner_answers_replay_only(monkeypatch):
    from tau_rules_view import _owner_verification

    class Owner:
        state = tau_authority.UNAVAILABLE

    monkeypatch.setattr(tau_authority, "current_owner", lambda: Owner())
    verified, replay_only, reason = _owner_verification(
        True, "aa" * 32, {"journal_head": "aa" * 32}
    )
    assert verified is False
    assert replay_only is True
    assert "UNAVAILABLE" in reason


def test_a_head_mismatch_is_unavailable():
    from tau_rules_view import _owner_verification

    with pytest.raises(RulesViewUnavailable, match="mismatch"):
        _owner_verification(True, "bb" * 32, {"journal_head": "aa" * 32})


def test_units_are_owned_by_the_transaction_sender_not_the_guard():
    from tau_rule_units import units_of_rule
    from tau_rules_view import _units

    account = "ab" * 48
    sender = "cd" * 48
    text = (
        "always ( (i12[t]:bv[384] = { #x" + account + " }:bv[384]) -> "
        "o26[t]:bv[24] = { 3 }:bv[24] )."
    )
    units, unmatched = _units(text, [])
    assert unmatched == [0]
    assert units[0]["owner"] is None
    assert units[0]["owners"] == []
    assert units[0]["status"] == "in_force"
    assert units[0]["guard"] == account
    assert units[0]["conditional"] is True

    unit = units_of_rule(text)[0]
    origin = {
        "tx_hash": "11" * 32,
        "unit_index": 0,
        "unit_sha256": unit["unit_sha256"],
        "unit_key": unit["unit_key"],
        "unit_text": unit["unit_text"],
        "sender": sender,
        "block_number": 4,
        "stream_names": unit["stream_names"],
    }
    units, unmatched = _units(text, [], [origin], 4)
    assert unmatched == []
    assert units[0]["owner"] == sender
    assert units[0]["guard"] == account


def test_units_take_ownership_from_the_origin_row():
    from tau_rule_units import units_of_rule
    from tau_rules_view import _units

    text = "always ( o26[t]:bv[24] = { 3 }:bv[24] )."
    unit = units_of_rule(text)[0]
    origin = {
        "tx_hash": "11" * 32,
        "unit_index": 0,
        "unit_sha256": unit["unit_sha256"],
        "unit_key": unit["unit_key"],
        "unit_text": unit["unit_text"],
        "sender": "cd" * 48,
        "block_number": 4,
        "stream_names": unit["stream_names"],
    }
    units, unmatched = _units(text, [], [origin], 4)
    assert unmatched == []
    assert units[0]["owner"] == "cd" * 48
    assert units[0]["status"] == "in_force"
    assert units[0]["installed_at"] == 4


def test_a_missing_origin_row_says_owner_unknown_not_a_stream_owner():
    from tau_rules_view import _units

    text = "always ( o26[t]:bv[24] = { 3 }:bv[24] )."
    units, unmatched = _units(text, [], [], 4)
    assert unmatched == [0]
    assert units[0]["status"] == "in_force"
    assert units[0]["owner"] is None
    assert units[0]["owners"] == []
    assert units[0]["mixed"] is False


def test_the_source_rule_hash_names_the_rule_that_wrote_a_unit():
    from tau_rules_view import _units, sha256_text

    rule = (
        "always ( o26[t]:bv[24] = { 3 }:bv[24] "
        "&& o27[t]:bv[24] = { 4 }:bv[24] )."
    )
    units, unmatched = _units(rule, [{"rule_text": rule}], [], 4)
    assert unmatched == [0, 1]
    assert [unit["source_rule_sha256"] for unit in units] == [
        sha256_text(rule), sha256_text(rule)
    ]


def test_a_replaced_unit_is_still_reported():
    from tau_rule_units import units_of_rule
    from tau_rules_view import _units

    old = "always ( o26[t]:bv[24] = { 7 }:bv[24] )."
    new = "always ( o26[t]:bv[24] = { 3 }:bv[24] )."
    old_unit = units_of_rule(old)[0]
    new_unit = units_of_rule(new)[0]
    origins = [
        {
            "tx_hash": "22" * 32,
            "unit_index": 0,
            "unit_sha256": old_unit["unit_sha256"],
            "unit_key": old_unit["unit_key"],
            "unit_text": old_unit["unit_text"],
            "sender": "ef" * 48,
            "block_number": 3,
            "stream_names": old_unit["stream_names"],
        },
        {
            "tx_hash": "33" * 32,
            "unit_index": 0,
            "unit_sha256": new_unit["unit_sha256"],
            "unit_key": new_unit["unit_key"],
            "unit_text": new_unit["unit_text"],
            "sender": "12" * 48,
            "block_number": 4,
            "stream_names": new_unit["stream_names"],
        },
    ]
    units, unmatched = _units(new, [], origins, 4)
    assert unmatched == []
    assert units[0]["status"] == "in_force"
    assert units[0]["owner"] == "12" * 48
    replaced = [unit for unit in units if not unit["current"]]
    assert replaced and replaced[0]["status"] == "not_in_force"
    assert replaced[0]["owner"] == "ef" * 48


def test_a_second_sender_partly_replaces_a_unit_and_the_status_says_so():
    from tau_rule_units import units_of_rule
    from tau_rules_view import _units

    old = "always ( ( o26[t]:bv[24] = { 7 }:bv[24] && o27[t]:bv[24] = { 9 }:bv[24] ) )."
    new = "always ( o26[t]:bv[24] = { 3 }:bv[24] )."
    old_unit = units_of_rule(old)[0]
    new_unit = units_of_rule(new)[0]
    origins = [
        {
            "tx_hash": "44" * 32,
            "unit_index": 0,
            "unit_sha256": old_unit["unit_sha256"],
            "unit_key": old_unit["unit_key"],
            "unit_text": old_unit["unit_text"],
            "sender": "aa" * 48,
            "block_number": 3,
            "stream_names": old_unit["stream_names"],
        },
        {
            "tx_hash": "55" * 32,
            "unit_index": 0,
            "unit_sha256": new_unit["unit_sha256"],
            "unit_key": new_unit["unit_key"],
            "unit_text": new_unit["unit_text"],
            "sender": "bb" * 48,
            "block_number": 4,
            "stream_names": new_unit["stream_names"],
        },
    ]
    units, unmatched = _units(new, [], origins, 4)
    assert unmatched == []
    assert units[0]["status"] == "in_force"
    assert units[0]["owner"] == "bb" * 48
    partial = [unit for unit in units if not unit["current"]]
    assert partial and partial[0]["status"] == "not_in_force"
    assert partial[0]["owner"] == "aa" * 48
    assert partial[0]["streams"] == ["o26", "o27"]


def test_a_guarded_unit_stays_in_force_and_only_overlaps_the_earlier_unit():
    from tau_rule_units import units_of_rule
    from tau_rules_view import _units

    account = "ab" * 48
    plain = "o26[t]:bv[24] = { 7 }:bv[24]"
    guarded = (
        "( i12[t]:bv[384] = { #x" + account + " }:bv[384] ) -> "
        "( o26[t]:bv[24] = { 3 }:bv[24] )"
    )
    text = "always ( ( " + plain + " ) && ( " + guarded + " ) )."
    parts = units_of_rule(text)
    assert len(parts) == 2
    origins = [
        {
            "tx_hash": "66" * 32,
            "unit_index": 0,
            "unit_sha256": parts[0]["unit_sha256"],
            "unit_key": parts[0]["unit_key"],
            "unit_text": parts[0]["unit_text"],
            "sender": "11" * 48,
            "block_number": 3,
            "stream_names": parts[0]["stream_names"],
        },
        {
            "tx_hash": "77" * 32,
            "unit_index": 0,
            "unit_sha256": parts[1]["unit_sha256"],
            "unit_key": parts[1]["unit_key"],
            "unit_text": parts[1]["unit_text"],
            "sender": "22" * 48,
            "block_number": 4,
            "stream_names": parts[1]["stream_names"],
        },
    ]
    units, unmatched = _units(text, [], origins, 4)
    assert unmatched == []
    assert [unit["status"] for unit in units] == ["in_force", "in_force"]
    assert units[0]["conditional"] is False
    assert units[1]["conditional"] is True
    assert units[1]["guard"] == account
    assert units[0]["overlaps"] == [1]
    assert units[1]["overlaps"] == [0]
    assert all(unit["status"] != "shadowed" for unit in units)


def test_two_accounts_with_the_same_text_both_own_the_unit():
    from tau_rule_units import units_of_rule
    from tau_rules_view import _units

    text = "always ( o26[t]:bv[24] = { 3 }:bv[24] )."
    unit = units_of_rule(text)[0]
    origins = [
        {
            "tx_hash": "88" * 32,
            "unit_index": 0,
            "unit_sha256": unit["unit_sha256"],
            "unit_key": unit["unit_key"],
            "unit_text": unit["unit_text"],
            "sender": "aa" * 48,
            "block_number": 3,
            "stream_names": unit["stream_names"],
        },
        {
            "tx_hash": "99" * 32,
            "unit_index": 0,
            "unit_sha256": unit["unit_sha256"],
            "unit_key": unit["unit_key"],
            "unit_text": unit["unit_text"],
            "sender": "bb" * 48,
            "block_number": 4,
            "stream_names": unit["stream_names"],
        },
    ]
    units, unmatched = _units(text, [], origins, 4)
    assert unmatched == []
    assert units[0]["status"] == "in_force"
    assert units[0]["owners"] == ["aa" * 48, "bb" * 48]
    assert units[0]["owner"] is None
    assert units[0]["mixed"] is True


def test_a_surviving_top_level_conjunct_keeps_its_origin_owner():
    """The run's shape: two conjuncts wrote two rows; one survives exactly."""
    from tau_rule_units import units_of_rule
    from tau_rules_view import _units

    old = "always ( o26[t]:bv[24] = { 7 }:bv[24] && o27[t]:bv[24] = { 9 }:bv[24] )."
    new = "always ( o27[t]:bv[24] = { 9 }:bv[24] )."
    origin_units = units_of_rule(old)
    assert len(origin_units) == 2
    origins = [
        {
            "tx_hash": "71" * 32,
            "unit_index": unit["unit_index"],
            "unit_sha256": unit["unit_sha256"],
            "unit_key": unit["unit_key"],
            "unit_text": unit["unit_text"],
            "sender": "71" * 48,
            "block_number": 3,
            "stream_names": unit["stream_names"],
        }
        for unit in origin_units
    ]
    units, unmatched = _units(new, [], origins, 4)
    assert unmatched == []
    survivor = next(unit for unit in units if unit["current"])
    assert survivor["status"] == "in_force"
    assert survivor["owner"] == "71" * 48
    lost = next(unit for unit in units if not unit["current"])
    assert lost["status"] == "not_in_force"
    assert lost["owner"] == "71" * 48


def test_a_partial_survivor_is_not_given_a_stream_owner():
    from tau_rule_units import units_of_rule
    from tau_rules_view import _units

    old = "always ( ( o26[t]:bv[24] = { 7 }:bv[24] && o27[t]:bv[24] = { 9 }:bv[24] ) )."
    new = "always ( o26[t]:bv[24] = { 3 }:bv[24] && o27[t]:bv[24] = { 9 }:bv[24] )."
    old_unit = units_of_rule(old)[0]
    origins = [
        {
            "tx_hash": "cc" * 32,
            "unit_index": 0,
            "unit_sha256": old_unit["unit_sha256"],
            "unit_key": old_unit["unit_key"],
            "unit_text": old_unit["unit_text"],
            "sender": "dd" * 48,
            "block_number": 3,
            "stream_names": old_unit["stream_names"],
        },
    ]
    units, unmatched = _units(new, [], origins, 4)
    assert unmatched == [0, 1]
    assert [unit["status"] for unit in units if unit["current"]] == [
        "in_force", "in_force"
    ]
    assert all(unit["owner"] is None for unit in units if unit["current"])
    old_rows = [unit for unit in units if not unit["current"]]
    assert old_rows and old_rows[0]["status"] == "partly_replaced"
    assert old_rows[0]["owner"] == "dd" * 48
    assert old_rows[0]["kept_inside"] == 1
    assert old_rows[0]["holds"] is False


def test_the_engine_alternative_keeps_both_guarded_origins_partly():
    from tau_rule_units import units_of_rule
    from tau_rules_view import _units

    old = units_of_rule(
        "always ( o26[t]:bv[24] = { 7 }:bv[24] )."
    )[0]
    guarded = units_of_rule(
        "always ( ( i12[t]:bv[384] = { #x" + "ab" * 48 + " }:bv[384] ) -> "
        "( o26[t]:bv[24] = { 3 }:bv[24] ) )."
    )[0]
    origins = [
        {
            "tx_hash": "ee" * 32,
            "unit_index": 0,
            "unit_sha256": old["unit_sha256"],
            "unit_key": old["unit_key"],
            "unit_text": old["unit_text"],
            "sender": "11" * 48,
            "block_number": 3,
            "stream_names": old["stream_names"],
        },
        {
            "tx_hash": "ff" * 32,
            "unit_index": 0,
            "unit_sha256": guarded["unit_sha256"],
            "unit_key": guarded["unit_key"],
            "unit_text": guarded["unit_text"],
            "sender": "22" * 48,
            "block_number": 4,
            "stream_names": guarded["stream_names"],
        },
    ]
    alternative = (
        "always ( i12[t]:bv[384] != { 123 }:bv[384] && "
        "o26[t]:bv[24] = { 7 }:bv[24] ) || always ( "
        "i12[t]:bv[384] != { 123 }:bv[384] || "
        "o26[t]:bv[24] = { 3 }:bv[24] )"
    )
    text = "always ( i0[t]:tau = 0 ) && ( " + alternative + " )"
    units, unmatched = _units(text, [], origins, 5)
    current = [unit for unit in units if unit["current"]]
    assert [unit["text"] for unit in current] == ["i0[t]:tau = 0", "( " + alternative + " )"]
    assert 1 in unmatched
    old_row = next(unit for unit in units if unit["owner"] == "11" * 48)
    new_row = next(unit for unit in units if unit["owner"] == "22" * 48)
    assert old_row["status"] == "partly_replaced"
    assert old_row["kept_inside"] == 1
    assert old_row["holds"] is False
    assert new_row["status"] == "partly_replaced"
    assert new_row["kept_inside"] == 1
    assert new_row["holds"] is False


def test_an_already_implied_rule_is_accepted_but_takes_no_revision():
    receipt = {
        "outcome": "ACCEPTED_NOOP", "accepted": True, "changed": False,
        "spec_revision_before": 4, "spec_revision_after": 4,
    }
    outcome = _shared_rule_outcome("always ( o26[t]:bv[24] = { 3 }:bv[24] ).", receipt)
    assert outcome["accepted"] is True
    assert outcome["changed"] is False
    assert outcome["revision_taken"] is False
    assert outcome["spec_revision"] == 4


def test_a_routed_clause_registration_records_its_clause_outcome():
    sk, pk = 8100, pubkey_hex(8100)
    chain = reg.Chain([(sk, pk)])
    sender_policy.set_evaluator("apply", reg.verdict_evaluator())

    tx = reg.routed_tx(sk, pk, reg.BLOCK_RULE)
    result = chain.apply([tx])

    assert not result.invalid_tx_ids, result.outcomes
    outcome = result.rule_outcomes[block_module.compute_tx_hash(tx)]
    assert outcome["path"] == "clause"
    assert outcome["outcome"] == "CLAUSE_REGISTERED"
    assert outcome["action"] == "registered"
    assert outcome["accepted"] is True
    assert outcome["changed"] is True
    assert outcome["revision_taken"] is False
    assert outcome["spec_revision"] is None
    assert outcome["acceptor"] == pk
    assert outcome["target_stream"] == reg.STREAM
    assert outcome["registry_root_before"] != outcome["registry_root_after"]
    assert outcome["clause_sha256"] == _sha(reg.BLOCK_BODY)
    assert chain.clause(pk) == reg.BLOCK_BODY


def test_a_clause_registered_by_accepting_an_offer_is_recorded_too():
    sk, pk = 8101, pubkey_hex(8101)
    chain = reg.Chain([(sk, pk)])
    sender_policy.set_evaluator("apply", reg.verdict_evaluator())

    offer = reg.offer_to(chain, pk, reg.BLOCK_RULE)
    tx = reg.accept_tx(sk, offer)
    result = chain.apply([tx])

    assert not result.invalid_tx_ids, result.outcomes
    outcome = result.rule_outcomes[block_module.compute_tx_hash(tx)]
    assert outcome["path"] == "clause"
    assert outcome["outcome"] == "CLAUSE_REGISTERED"
    assert outcome["via"] == "rule_offer_accept"
    assert outcome["accepted"] is True
    assert chain.clause(pk) == reg.BLOCK_BODY


def test_a_confirmed_rule_tx_exposes_the_persisted_outcome(temp_database, container):
    rule = "always ( o26[t]:bv[24] = { 7 }:bv[24] )."
    tx = {"tx_id": "caller-chosen-id", "operations": {"0": rule}}
    legacy = {"tx_id": "legacy-rule-id", "operations": {"0": rule}}
    transfer = {"tx_id": "plain-transfer", "operations": {"1": []}}
    block = block_module.Block.create(
        block_number=1, previous_hash="00" * 32,
        transactions=[tx, legacy, transfer], proposer_pubkey="a" * 96,
        timestamp=1_700_000_001,
    )
    outcome = {
        "path": "shared", "outcome": "ACCEPTED_CHANGED", "accepted": True,
        "changed": True, "revision_taken": True,
        "spec_revision_before": 7, "spec_revision_after": 8,
        "spec_revision": 8, "rule_sha256": _sha(rule),
    }
    # The block's tx_ids are content hashes, not the caller's tx_id. Recording
    # under the tx_id would leave the confirmed lookup with no row.
    _commit(block, {block.tx_ids[0]: outcome})

    data = _status(container, block.tx_ids[0])
    assert data["status"] == "confirmed"
    recorded = data["rule_outcome"]
    assert recorded["revision_taken"] is True
    assert recorded["spec_revision"] == 8
    assert recorded["spec_revision_before"] == 7
    assert recorded["path"] == "shared"
    assert db.get_rule_outcome(block.tx_ids[0], block.block_hash)["changed"] is True

    # A rule transaction from before outcomes were recorded is distinguished
    # from one that simply has no evaluator step.
    assert _status(container, block.tx_ids[1])["rule_outcome"] == {
        "status": "not_recorded"
    }
    # Non-rule transactions do not gain an empty field.
    assert "rule_outcome" not in _status(container, block.tx_ids[2])


def test_a_block_without_tx_ids_still_resolves_its_rule_tx(temp_database,
                                                         container):
    rule = "always ( o26[t]:bv[24] = { 7 }:bv[24] )."
    tx = {"tx_id": "legacy-block", "operations": {"0": rule}}
    block = block_module.Block.create(
        block_number=1, previous_hash="00" * 32, transactions=[tx],
        proposer_pubkey="a" * 96, timestamp=1_700_000_001,
    )
    _commit(block, {})

    # A block stored before tx_ids was part of the artifact still has the
    # transactions; status must derive the id and answer, not drop the field.
    with db._db_lock:
        row = db._db_conn.execute(
            "SELECT block_data FROM blocks WHERE block_hash = ?",
            (block.block_hash,),
        ).fetchone()
        data = json.loads(row[0])
        data.pop("tx_ids", None)
        db._db_conn.execute(
            "UPDATE blocks SET block_data = ? WHERE block_hash = ?",
            (json.dumps(data), block.block_hash),
        )
        db._db_conn.commit()

    status = _status(container, block.tx_ids[0])
    assert status["rule_outcome"] == {"status": "not_recorded"}


def test_a_clause_outcome_writes_the_historical_registry_row(temp_database):
    body = reg.BLOCK_BODY
    tx = {"tx_id": "clause-id", "tx_type": "user_tx",
          "operations": {"0": reg.BLOCK_RULE}}
    block = block_module.Block.create(
        block_number=1, previous_hash="00" * 32, transactions=[tx],
        proposer_pubkey="a" * 96, timestamp=1_700_000_001,
    )
    acceptor = pubkey_hex(8102)
    outcome = {
        "path": "clause", "outcome": "CLAUSE_REGISTERED", "action": "registered",
        "accepted": True, "changed": True, "revision_taken": False,
        "spec_revision": None, "acceptor": acceptor,
        "target_stream": reg.STREAM, "clause_body": body,
        "clause_sha256": _sha(body), "registry_root_after": "00",
    }
    _commit(block, {block.tx_ids[0]: outcome})

    rows = db.load_rule_clause_history_through(1)
    assert len(rows) == 1
    assert rows[0]["tx_hash"] == block.tx_ids[0]
    assert rows[0]["acceptor_pubkey"] == acceptor
    assert rows[0]["action"] == "registered"
    assert rows[0]["clause_body"] == body
    assert db.get_rule_outcome(block.tx_ids[0], block.block_hash)["acceptor"] == acceptor


def _sha(text):
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_an_accepted_rule_tx_writes_its_unit_origin(temp_database):
    rule = "always ( o26[t]:bv[24] = { 7 }:bv[24] )."
    sender = "cd" * 48
    tx = {"tx_id": "origin-id", "tx_type": "user_tx",
          "operations": {"0": rule}, "sender_pubkey": sender}
    block = block_module.Block.create(
        block_number=1, previous_hash="00" * 32, transactions=[tx],
        proposer_pubkey="a" * 96, timestamp=1_700_000_001,
    )
    outcome = {
        "path": "shared", "outcome": "ACCEPTED", "accepted": True,
        "changed": True, "revision_taken": True,
        "spec_revision_before": 0, "spec_revision_after": 1,
    }
    _commit(block, {block.tx_ids[0]: outcome})

    rows = db.load_rule_unit_origins()
    assert len(rows) == 1
    assert rows[0]["tx_hash"] == block.tx_ids[0]
    assert rows[0]["block_hash"] == block.block_hash
    assert rows[0]["sender"] == sender
    assert rows[0]["unit_key"] == "o26[t]:bv[24] = { 7 }:bv[24]"
    assert rows[0]["unit_sha256"]
    assert rows[0]["stream_names"] == ["o26"]
    assert db.load_rule_unit_origins_for_tx(block.tx_ids[0]) == rows


def test_a_rejected_rule_tx_writes_no_origin(temp_database):
    rule = "always ( o26[t]:bv[24] = { 7 }:bv[24] )."
    tx = {"tx_id": "rejected-id", "tx_type": "user_tx",
          "operations": {"0": rule}, "sender_pubkey": "cd" * 48}
    block = block_module.Block.create(
        block_number=1, previous_hash="00" * 32, transactions=[tx],
        proposer_pubkey="a" * 96, timestamp=1_700_000_001,
    )
    outcome = {
        "path": "shared", "outcome": "REJECTED", "accepted": False,
        "changed": False, "revision_taken": False,
        "spec_revision_before": 0, "spec_revision_after": 0,
    }
    _commit(block, {block.tx_ids[0]: outcome})
    assert db.load_rule_unit_origins() == []


def test_a_failed_rule_change_is_listed_with_its_reason(monkeypatch, temp_database):
    from tau_rules_view import _failed_changes_at

    tx_hash = "66" * 32
    block_hash = "77" * 32
    sender = "cd" * 48
    row = {
        "tx_hash": tx_hash,
        "block_hash": block_hash,
        "tx_index": 0,
        "outcome": "CLAUSE_REJECTED",
        "accepted": False,
        "detail": {
            "action": "rejected",
            "target_stream": 5,
            "detail": "o5 clause ignored (does not build: bad body)",
        },
    }
    monkeypatch.setattr(
        db, "load_rule_outcomes_through", lambda *args, **kwargs: [row]
    )
    monkeypatch.setattr(
        db, "get_block_by_hash",
        lambda h: {"tx_ids": [tx_hash], "transactions": [{"sender_pubkey": sender}]},
    )

    failed = _failed_changes_at(1, block_hash)
    assert len(failed) == 1
    assert failed[0]["tx_hash"] == tx_hash
    assert failed[0]["sender"] == sender
    assert failed[0]["kind"] == 1
    assert "does not build" in failed[0]["reason"]


def test_the_view_reports_the_authority_chain_at_the_same_block():
    from tau_rules_view import authority_chain

    def clause(stream, body):
        return {
            "target_stream": stream,
            "clause_body": body,
            "sha256": _sha(body),
            "tx_hash": f"tx-{stream}",
            "block_number": 4,
            "block_hash": "88" * 32,
        }

    clauses = [
        clause(5, "policy"),
        clause(0xFFFFFFFF, "guard"),
        clause(0xFFFFFFFE, "r2 rule"),
    ]
    chain = authority_chain(clauses)
    assert [row["level"] for row in chain] == [0, 1, 2]
    assert [row["name"] for row in chain] == ["R0 policy", "R1 guard", "R2"]
    assert all(row["block_number"] == 4 for row in chain)
    assert all(row["tx_hash"] for row in chain)
