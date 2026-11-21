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


def test_units_report_the_i12_guard_account():
    from tau_rules_view import _units

    account = "ab" * 48
    text = (
        "always ( (i12[t]:bv[384] = { #x" + account + " }:bv[384]) -> "
        "o26[t]:bv[24] = { 3 }:bv[24] )."
    )
    units, unmatched = _units(text, [])
    assert unmatched == [0]
    assert units[0]["account"] == account

    plain, _ = _units("always ( o27[t]:bv[24] = { 9 }:bv[24] ).", [])
    assert plain[0]["account"] is None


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
