"""The active-rules view is the spec the engine runs, rebuilt from the journal.

The append-only application-rules text keeps the displaced unit; the engine's
own text does not. These tests commit the maintainer's #42 probe through the real
journal and ask the read-only view for the answer at the head and at an older
height.
"""
import json
import os
import sqlite3
import subprocess
import sys
import types

import pytest

import db
from bls_keys import pubkey_hex
from block import Block, compute_tx_hash
from commands import getactiverules, gettxstatus
from tau_rules_view import RulesViewUnavailable, active_rules_view, canonical_spec_at


def _native_available():
    try:
        import tau_native
        tau_native.load_tau_module()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _native_available(), reason="native tau module not built"
)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROBE_A = "always ( o26[t]:bv[24] = { 7 }:bv[24] && o27[t]:bv[24] = { 9 }:bv[24] )."
PROBE_B = "always ( o26[t]:bv[24] = { 3 }:bv[24] )."
GUARD_ACCOUNT = "ab" * 48
PROBE_GUARD_BASE = "always ( o26[t]:bv[24] = { 7 }:bv[24] )."
PROBE_GUARDED = (
    "always ( ( i12[t]:bv[384] = { #x" + GUARD_ACCOUNT + " }:bv[384] ) -> "
    "( o26[t]:bv[24] = { 3 }:bv[24] ) )."
)


def _plan(rules):
    import tau_reconstruction

    planned = tau_reconstruction.plan_representation(history_rules=rules)
    return tau_reconstruction.RepresentationPlan(
        width=planned.width,
        interned=frozenset(),
        plain=frozenset(planned.interned | planned.plain),
    )


def _record(rules):
    """Run the rules on a real worker and return the journal rows it owns."""
    import tau_allocator
    import tau_authority
    import tau_commit
    import tau_journal
    import tau_session

    plan = _plan(rules)
    allocator = tau_allocator.Allocator(
        tau_allocator.DbMappingSnapshot(), width=plan.width, label="active-rules-test"
    )
    journal = tau_journal.Journal(authoritative=False)
    session = tau_session.WorkerSession.spawn(
        tau_authority.program_baseline(), allocation=allocator, plan=plan
    )
    session.journal = journal
    try:
        for rule in rules:
            result = session.apply_rule(rule)
            assert result == "ok", (rule, session.last_receipt())
        live_text = session.current_spec()
        rows = [tau_commit._entry_row(entry) for entry in journal.entries()]
    finally:
        session.dispose()
    return rows, live_text, plan


def _commit(temp_database, rows, plan, rules_per_block):
    """Commit the rows as separate canonical blocks, one rule per block."""
    genesis = Block.create(
        block_number=0, previous_hash="00" * 32, transactions=[],
        proposer_pubkey="11" * 48, timestamp=1699999999,
    )
    db.add_block(genesis)
    previous = genesis.block_hash
    offset = 0
    last = None
    for block_number, count in enumerate(rules_per_block, start=1):
        block = Block.create(
            block_number=block_number,
            previous_hash=previous,
            transactions=[],
            proposer_pubkey="11" * 48,
            timestamp=1700000000 + block_number,
        )
        delta_rows = rows[offset:offset + count]
        offset += count
        db.commit_prepared_block(
            execution_id=f"probe-{block_number}",
            tip=block.block_hash,
            parent=previous,
            journal_entries=delta_rows,
            expected_journal_seq=offset - count,
            allocation_delta={},
            expected_epoch=db.shrink_mapping_epoch(),
            journal_head=delta_rows[-1]["link"],
            allocator_digest="0:test",
            plan_id=plan.plan_id,
            plan_json=plan.to_json(),
            spec_revision=offset,
            time_point=offset,
            block=block,
            rule_outcomes={},
        )
        previous = block.block_hash
        last = block
    db.set_chain_state_value("canonical_head_hash", last.block_hash)
    return last


_CHILD_VIEW = r"""
import json
import sys

import config
import db

config.set_database_path(sys.argv[1])
db.init_db()
from tau_rules_view import active_rules_view

view = active_rules_view()
print(json.dumps({
    "text": view["running_spec"]["text"],
    "sha256": view["running_spec"]["sha256"],
    "spec_revision": view["running_spec"]["spec_revision"],
}))
"""


def _child_view(db_path):
    """Read the view in a fresh process, exactly as another node would."""
    proc = subprocess.run(
        [sys.executable, "-c", _CHILD_VIEW, db_path],
        cwd=REPO, capture_output=True, text=True, timeout=180,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_the_view_reports_the_engine_text_not_the_append_only_history(temp_database):
    rows, live_text, plan = _record([PROBE_A, PROBE_B])
    head = _commit(temp_database, rows, plan, [1, 1])

    view = active_rules_view()
    assert view["height"] == 2
    assert view["block_hash"] == head.block_hash
    text = view["running_spec"]["text"]
    assert text == live_text
    assert "o26[t]:bv[24] = { 3 }" in text
    assert "o27[t]:bv[24] = { 9 }" in text
    assert "o26[t]:bv[24] = { 7 }" not in text

    # Top-level conjuncts carry the journal rule they came from. The baseline
    # is not a rule, so it stays in `unmatched`. A rule unit with no exact
    # origin row is also unmatched; the view does not guess an owner.
    units = view["running_spec"]["units"]
    rule_units = [u for u in units if "o26[t]" in u["text"]]
    assert rule_units
    assert all(u["source_rule_sha256"] for u in rule_units)
    # This run committed journal rows but no origin table rows. The view must
    # say owner unknown and list the units, not invent a stream owner.
    assert all(u["owner"] is None for u in rule_units)
    assert all(u["index"] in view["running_spec"]["unmatched"]
               for u in rule_units)

    # A second fresh reconstruction, not the cached string, gives the same answer.
    import tau_rules_view
    with tau_rules_view._SPEC_CACHE_LOCK:
        tau_rules_view._SPEC_CACHE.clear()
    again = active_rules_view()
    assert again["running_spec"]["text"] == text
    assert again["running_spec"]["sha256"] == view["running_spec"]["sha256"]


def test_a_second_process_and_a_replay_give_the_same_text_and_hash(temp_database):
    rows, _live_text, plan = _record([PROBE_A, PROBE_B])
    _commit(temp_database, rows, plan, [1, 1])
    view = active_rules_view()

    # A second node holding the same committed journal, read from a separate
    # process, must agree. The child also rebuilds from block 0: that is the
    # replay path, not a cached string from this process.
    second_path = temp_database + ".second"
    with db._db_lock:
        dest = sqlite3.connect(second_path)
        try:
            db._db_conn.backup(dest)
        finally:
            dest.close()
    expected = {
        "text": view["running_spec"]["text"],
        "sha256": view["running_spec"]["sha256"],
        "spec_revision": view["running_spec"]["spec_revision"],
    }
    assert _child_view(second_path) == expected
    assert _child_view(temp_database) == expected


def test_an_earlier_block_answer_matches_the_journal_prefix(temp_database):
    rows, live_text, plan = _record([PROBE_A, PROBE_B])
    _commit(temp_database, rows, plan, [1, 1])

    old = active_rules_view(height=1)
    text = old["running_spec"]["text"]
    assert "o26[t]:bv[24] = { 7 }" in text
    assert "o27[t]:bv[24] = { 9 }" in text
    assert "o26[t]:bv[24] = { 3 }" not in text
    assert old["running_spec"]["spec_revision"] == 1

    head = canonical_spec_at()
    assert head["text"] == live_text
    assert head["spec_revision"] == 2
    assert head["sha256"] != old["running_spec"]["sha256"]


def test_a_reorg_changes_the_answer_to_the_new_canonical_chain(temp_database):
    rows, _live_text, plan = _record([PROBE_A, PROBE_B])
    _commit(temp_database, rows, plan, [1, 1])

    # A clause action from a block at the same height that is not on the
    # canonical path must not leak into the historical registry.
    with db._db_lock:
        db._db_conn.execute(
            "INSERT INTO rule_clause_history_v1 "
            "(block_hash, block_number, tx_hash, acceptor_pubkey, "
            " target_stream, action, clause_body) VALUES (?,?,?,?,?,?,?)",
            ("ff" * 32, 1, "ee" * 32, "ab" * 48, 5, "registered",
             "always ( false )."),
        )
        db._db_conn.commit()

    view = active_rules_view(height=1)
    assert view["clauses"] == []
    assert view["clauses_complete"] is True


def test_the_command_is_a_read_only_envelope_over_the_same_view(temp_database):
    rows, live_text, plan = _record([PROBE_A, PROBE_B])
    _commit(temp_database, rows, plan, [1, 1])

    container = types.SimpleNamespace(db=db)
    response = json.loads(getactiverules.execute("getactiverules", container))
    assert response["status"] == "ok"
    assert response["data"]["available"] is True
    assert response["data"]["running_spec"]["text"] == live_text
    assert response["data"]["clauses_complete"] is True

    bad = json.loads(getactiverules.execute("getactiverules not-a-key", container))
    assert bad["status"] == "error"
    assert bad["error"]["code"] == "INVALID_PARAMS"


def test_a_rebuild_answers_unavailable_not_the_stored_text(temp_database):
    # A canonical block with no commit record at all: there is no history to
    # rebuild from, so the answer must be "unavailable", never a guess.
    block = Block.create(
        block_number=1, previous_hash="00" * 32, transactions=[],
        proposer_pubkey="11" * 48, timestamp=1700000001,
    )
    db.add_block(block)
    db.set_chain_state_value("canonical_head_hash", block.block_hash)

    with pytest.raises(RulesViewUnavailable):
        canonical_spec_at()

    container = types.SimpleNamespace(db=db)
    response = json.loads(getactiverules.execute("getactiverules", container))
    assert response["status"] == "ok"
    assert response["data"]["available"] is False
    assert response["data"]["running_spec"] is None
    assert "journal" in response["data"]["reason"]


def test_engine_apply_then_the_view_reports_the_displaced_rule(temp_database):
    """The whole path: apply two shared rules, commit their journal, read it back."""
    from unittest.mock import patch

    import test_clause_registration as reg
    from consensus import sender_policy
    from consensus.engine import ActiveConsensusView, TauConsensusEngine

    import tau_allocator
    import tau_authority
    import tau_commit
    import tau_reconstruction
    import tau_session

    sk, pk = 8300, pubkey_hex(8300)
    chain = reg.Chain([(sk, pk)])
    sender_policy.set_evaluator("apply", reg.verdict_evaluator())

    planned = tau_reconstruction.plan_representation(history_rules=[PROBE_A, PROBE_B])
    plan = tau_reconstruction.RepresentationPlan(
        width=planned.width, interned=frozenset(),
        plain=frozenset(planned.interned | planned.plain),
    )
    allocator = tau_allocator.Allocator(
        tau_allocator.DbMappingSnapshot(), width=plan.width, label="apply-view"
    )
    session = tau_session.WorkerSession.spawn(
        tau_authority.program_baseline(), allocation=allocator, plan=plan
    )
    try:
        genesis = Block.create(
            block_number=0, previous_hash="00" * 32, transactions=[],
            proposer_pubkey=reg.ap.ALICE, timestamp=1234567889,
        )
        db.add_block(genesis)
        previous = genesis.block_hash
        snapshot = chain.snapshot
        seen = 0
        for index, rule in enumerate((PROBE_A, PROBE_B)):
            tx = reg.routed_tx(sk, pk, rule, seq=index)
            block = Block.create(
                block_number=chain.height + index,
                previous_hash=previous,
                transactions=[tx],
                proposer_pubkey=reg.ap.ALICE,
                timestamp=1234567890 + index,
            )
            view = ActiveConsensusView(
                target_height=block.header.block_number,
                consensus_rules=snapshot.metadata["consensus_rules_state"],
                active_validators=[bytes.fromhex(reg.ap.ALICE)],
                mechanism_specific_metadata={
                    "poa": True, "approval_slots_active": True,
                },
            )
            with patch("tau_manager.communicate_with_tau", return_value="T"), \
                 patch("tau_manager.communicate_with_tau_multi",
                       return_value={1: "0", 5: "1", 8: "0", 9: "0"}), \
                 patch("chain_state.get_application_rules_state", return_value=""), \
                 patch("chain_state.save_application_rules_state"), \
                 patch("tau_manager.tau_ready") as ready:
                ready.is_set.return_value = True
                result = TauConsensusEngine().apply_block(
                    view, block, snapshot, session=session
                )
            assert not result.invalid_tx_ids, result.outcomes

            entries = session.journal.entries()
            delta = entries[seen:]
            first_seq = seen
            seen = len(entries)
            assert delta
            assert any(entry.kind == "revision" for entry in delta)
            rows = [tau_commit._entry_row(entry) for entry in delta]
            tx_hash = compute_tx_hash(tx)
            outcome = result.rule_outcomes[tx_hash]
            assert outcome["spec_revision_after"] == index + 1
            db.commit_prepared_block(
                execution_id=f"view-{block.block_hash}",
                tip=block.block_hash, parent=block.header.previous_hash,
                journal_entries=rows, expected_journal_seq=first_seq,
                allocation_delta={},
                expected_epoch=db.shrink_mapping_epoch(),
                journal_head=rows[-1]["link"], allocator_digest="0:test",
                plan_id=plan.plan_id, plan_json=plan.to_json(), block=block,
                spec_revision=outcome["spec_revision_after"],
                rule_outcomes=result.rule_outcomes,
            )
            db.set_chain_state_value("canonical_head_hash", block.block_hash)
            db.set_chain_state_value(
                "canonical_head_number", str(block.header.block_number)
            )
            previous = block.block_hash
            snapshot = result.next_snapshot

        answer = active_rules_view()
        text = answer["running_spec"]["text"]
        assert "o26[t]:bv[24] = { 3 }" in text
        assert "o27[t]:bv[24] = { 9 }" in text
        assert "o26[t]:bv[24] = { 7 }" not in text
        assert answer["running_spec"]["spec_revision"] == 2
        assert answer["height"] == chain.height + 1

        # The status is the engine result: the two current conjuncts are in
        # force. The engine split PROBE_A into o26=7 and o27=9, so the
        # surviving o27 unit matches its exact origin row and keeps the
        # sender as owner. The old o26=7 is not_in_force. No stream fallback
        # is used or needed.
        units = answer["running_spec"]["units"]
        current = [unit for unit in units if unit["current"]]
        current_new = next(
            unit for unit in current
            if "o26[t]:bv[24] = { 3 }" in unit["text"]
        )
        current_old_part = next(
            unit for unit in current
            if "o27[t]:bv[24] = { 9 }" in unit["text"]
        )
        assert current_new["status"] == "in_force"
        assert current_new["owner"] is not None
        assert current_old_part["status"] == "in_force"
        assert current_old_part["owner"] == current_new["owner"]
        historical = [
            unit for unit in units
            if not unit["current"] and "o26[t]:bv[24] = { 7 }" in unit["text"]
        ]
        assert historical and historical[0]["status"] == "not_in_force"
        assert historical[0]["owner"] == current_new["owner"]
        rule_indexes = {current_new["index"], current_old_part["index"]}
        assert not (rule_indexes & set(answer["running_spec"]["unmatched"]))

        old = active_rules_view(height=chain.height)
        assert "o26[t]:bv[24] = { 7 }" in old["running_spec"]["text"]
        assert old["running_spec"]["spec_revision"] == 1
    finally:
        session.dispose()
        sender_policy.set_evaluator("apply", None)


def test_engine_apply_keeps_both_guarded_origins_partly(temp_database):
    """The guarded alternative through apply: both origin rows point into it."""
    from unittest.mock import patch

    import test_clause_registration as reg
    from consensus import sender_policy
    from consensus.engine import ActiveConsensusView, TauConsensusEngine

    import tau_allocator
    import tau_authority
    import tau_commit
    import tau_reconstruction
    import tau_session

    sk, pk = 8301, pubkey_hex(8301)
    chain = reg.Chain([(sk, pk)])
    sender_policy.set_evaluator("apply", reg.verdict_evaluator())

    planned = tau_reconstruction.plan_representation(
        history_rules=[PROBE_GUARD_BASE, PROBE_GUARDED]
    )
    plan = tau_reconstruction.RepresentationPlan(
        width=planned.width, interned=frozenset(),
        plain=frozenset(planned.interned | planned.plain),
    )
    allocator = tau_allocator.Allocator(
        tau_allocator.DbMappingSnapshot(), width=plan.width,
        label="apply-guarded-view",
    )
    session = tau_session.WorkerSession.spawn(
        tau_authority.program_baseline(), allocation=allocator, plan=plan
    )
    try:
        genesis = Block.create(
            block_number=0, previous_hash="00" * 32, transactions=[],
            proposer_pubkey=reg.ap.ALICE, timestamp=1234567889,
        )
        db.add_block(genesis)
        previous = genesis.block_hash
        snapshot = chain.snapshot
        seen = 0
        for index, rule in enumerate((PROBE_GUARD_BASE, PROBE_GUARDED)):
            tx = reg.routed_tx(sk, pk, rule, seq=index)
            block = Block.create(
                block_number=chain.height + index,
                previous_hash=previous,
                transactions=[tx],
                proposer_pubkey=reg.ap.ALICE,
                timestamp=1234567890 + index,
            )
            view = ActiveConsensusView(
                target_height=block.header.block_number,
                consensus_rules=snapshot.metadata["consensus_rules_state"],
                active_validators=[bytes.fromhex(reg.ap.ALICE)],
                mechanism_specific_metadata={
                    "poa": True, "approval_slots_active": True,
                },
            )
            with patch("tau_manager.communicate_with_tau", return_value="T"), \
                 patch("tau_manager.communicate_with_tau_multi",
                       return_value={1: "0", 5: "1", 8: "0", 9: "0"}), \
                 patch("chain_state.get_application_rules_state", return_value=""), \
                 patch("chain_state.save_application_rules_state"), \
                 patch("tau_manager.tau_ready") as ready:
                ready.is_set.return_value = True
                result = TauConsensusEngine().apply_block(
                    view, block, snapshot, session=session
                )
            assert not result.invalid_tx_ids, result.outcomes
            entries = session.journal.entries()
            delta = entries[seen:]
            first_seq = seen
            seen = len(entries)
            rows = [tau_commit._entry_row(entry) for entry in delta]
            tx_hash = compute_tx_hash(tx)
            outcome = result.rule_outcomes[tx_hash]
            db.commit_prepared_block(
                execution_id=f"guarded-view-{block.block_hash}",
                tip=block.block_hash, parent=block.header.previous_hash,
                journal_entries=rows, expected_journal_seq=first_seq,
                allocation_delta={},
                expected_epoch=db.shrink_mapping_epoch(),
                journal_head=rows[-1]["link"] if rows else None,
                allocator_digest="0:test", plan_id=plan.plan_id,
                plan_json=plan.to_json(), block=block,
                spec_revision=outcome["spec_revision_after"],
                rule_outcomes=result.rule_outcomes,
            )
            db.set_chain_state_value("canonical_head_hash", block.block_hash)
            db.set_chain_state_value(
                "canonical_head_number", str(block.header.block_number)
            )
            previous = block.block_hash
            snapshot = result.next_snapshot

        answer = active_rules_view()
        text = answer["running_spec"]["text"]
        assert "||" in text
        alternative = next(
            unit for unit in answer["running_spec"]["units"]
            if "||" in unit["text"] and "o26[t]" in unit["text"]
        )
        assert alternative["status"] == "in_force"
        assert alternative["owner"] is None
        assert alternative["index"] in answer["running_spec"]["unmatched"]
        origins = [unit for unit in answer["running_spec"]["units"]
                   if not unit["current"] and unit["owner"] == pk.lower()]
        assert len(origins) == 2, origins
        for origin in origins:
            assert origin["status"] == "partly_replaced"
            assert origin["kept_inside"] == alternative["index"]
            assert origin["holds"] is False
    finally:
        session.dispose()
        sender_policy.set_evaluator("apply", None)


def test_engine_apply_records_two_senders_of_one_text(temp_database):
    """The same rule from two accounts: one engine copy, both owners listed."""
    from unittest.mock import patch

    import test_clause_registration as reg
    from consensus import sender_policy
    from consensus.engine import ActiveConsensusView, TauConsensusEngine

    import tau_allocator
    import tau_authority
    import tau_commit
    import tau_reconstruction
    import tau_session

    sk_a, pk_a = 8310, pubkey_hex(8310)
    sk_b, pk_b = 8311, pubkey_hex(8311)
    chain = reg.Chain([(sk_a, pk_a), (sk_b, pk_b)])
    sender_policy.set_evaluator("apply", reg.verdict_evaluator())

    planned = tau_reconstruction.plan_representation(history_rules=[PROBE_A])
    plan = tau_reconstruction.RepresentationPlan(
        width=planned.width, interned=frozenset(),
        plain=frozenset(planned.interned | planned.plain),
    )
    allocator = tau_allocator.Allocator(
        tau_allocator.DbMappingSnapshot(), width=plan.width,
        label="apply-same-text-view",
    )
    session = tau_session.WorkerSession.spawn(
        tau_authority.program_baseline(), allocation=allocator, plan=plan
    )
    try:
        genesis = Block.create(
            block_number=0, previous_hash="00" * 32, transactions=[],
            proposer_pubkey=reg.ap.ALICE, timestamp=1234567889,
        )
        db.add_block(genesis)
        previous = genesis.block_hash
        snapshot = chain.snapshot
        seen = 0
        for index, (sk, pk) in enumerate(((sk_a, pk_a), (sk_b, pk_b))):
            tx = reg.routed_tx(sk, pk, PROBE_A, seq=0)
            block = Block.create(
                block_number=chain.height + index,
                previous_hash=previous,
                transactions=[tx],
                proposer_pubkey=reg.ap.ALICE,
                timestamp=1234567890 + index,
            )
            view = ActiveConsensusView(
                target_height=block.header.block_number,
                consensus_rules=snapshot.metadata["consensus_rules_state"],
                active_validators=[bytes.fromhex(reg.ap.ALICE)],
                mechanism_specific_metadata={
                    "poa": True, "approval_slots_active": True,
                },
            )
            with patch("tau_manager.communicate_with_tau", return_value="T"), \
                 patch("tau_manager.communicate_with_tau_multi",
                       return_value={1: "0", 5: "1", 8: "0", 9: "0"}), \
                 patch("chain_state.get_application_rules_state", return_value=""), \
                 patch("chain_state.save_application_rules_state"), \
                 patch("tau_manager.tau_ready") as ready:
                ready.is_set.return_value = True
                result = TauConsensusEngine().apply_block(
                    view, block, snapshot, session=session
                )
            assert not result.invalid_tx_ids, result.outcomes
            entries = session.journal.entries()
            delta = entries[seen:]
            first_seq = seen
            seen = len(entries)
            rows = [tau_commit._entry_row(entry) for entry in delta]
            tx_hash = compute_tx_hash(tx)
            outcome = result.rule_outcomes[tx_hash]
            db.commit_prepared_block(
                execution_id=f"same-text-view-{block.block_hash}",
                tip=block.block_hash, parent=block.header.previous_hash,
                journal_entries=rows, expected_journal_seq=first_seq,
                allocation_delta={},
                expected_epoch=db.shrink_mapping_epoch(),
                journal_head=rows[-1]["link"] if rows else None,
                allocator_digest="0:test", plan_id=plan.plan_id,
                plan_json=plan.to_json(), block=block,
                spec_revision=outcome["spec_revision_after"],
                rule_outcomes=result.rule_outcomes,
            )
            db.set_chain_state_value("canonical_head_hash", block.block_hash)
            db.set_chain_state_value(
                "canonical_head_number", str(block.header.block_number)
            )
            previous = block.block_hash
            snapshot = result.next_snapshot

        answer = active_rules_view()
        units = [unit for unit in answer["running_spec"]["units"]
                 if unit["current"]
                 and ("o26[t]" in unit["text"] or "o27[t]" in unit["text"])]
        assert len(units) == 2, units
        for unit in units:
            assert unit["status"] == "in_force"
            assert unit["owners"] == sorted([pk_a.lower(), pk_b.lower()])
            assert unit["owner"] is None
            assert unit["mixed"] is True
    finally:
        session.dispose()
        sender_policy.set_evaluator("apply", None)


def test_engine_apply_records_the_shared_revision_then_status_serves_it(temp_database):
    """The second check, end to end: apply -> persist -> confirmed status."""
    from unittest.mock import patch

    import test_clause_registration as reg
    from consensus import sender_policy
    from consensus.engine import ActiveConsensusView, TauConsensusEngine

    import tau_allocator
    import tau_authority
    import tau_reconstruction
    import tau_session

    sk, pk = 8200, pubkey_hex(8200)
    chain = reg.Chain([(sk, pk)])
    sender_policy.set_evaluator("apply", reg.verdict_evaluator())

    planned = tau_reconstruction.plan_representation(history_rules=[PROBE_A])
    plan = tau_reconstruction.RepresentationPlan(
        width=planned.width, interned=frozenset(),
        plain=frozenset(planned.interned | planned.plain),
    )
    allocator = tau_allocator.Allocator(
        tau_allocator.DbMappingSnapshot(), width=plan.width, label="apply-outcome"
    )
    session = tau_session.WorkerSession.spawn(
        tau_authority.program_baseline(), allocation=allocator, plan=plan
    )
    tx = reg.routed_tx(sk, pk, PROBE_A)
    view = ActiveConsensusView(
        target_height=chain.height,
        consensus_rules=chain.snapshot.metadata["consensus_rules_state"],
        active_validators=[bytes.fromhex(reg.ap.ALICE)],
        mechanism_specific_metadata={"poa": True, "approval_slots_active": True},
    )
    block = Block.create(
        block_number=chain.height, previous_hash="00" * 32, transactions=[tx],
        proposer_pubkey=reg.ap.ALICE, timestamp=1234567890,
    )
    try:
        with patch("tau_manager.communicate_with_tau", return_value="T"), \
             patch("tau_manager.communicate_with_tau_multi",
                   return_value={1: "0", 5: "1", 8: "0", 9: "0"}), \
             patch("chain_state.get_application_rules_state", return_value=""), \
             patch("chain_state.save_application_rules_state"), \
             patch("tau_manager.tau_ready") as ready:
            ready.is_set.return_value = True
            result = TauConsensusEngine().apply_block(
                view, block, chain.snapshot, session=session
            )

        tx_hash = compute_tx_hash(tx)
        assert tx_hash == block.tx_ids[0]
        assert not result.invalid_tx_ids, result.outcomes
        outcome = result.rule_outcomes[tx_hash]
        assert outcome["path"] == "shared"
        assert outcome["revision_taken"] is True
        assert outcome["spec_revision_before"] == 0
        assert outcome["spec_revision_after"] == 1
        assert outcome["spec_revision"] == 1

        db.commit_prepared_block(
            execution_id=f"shared-{block.block_hash}",
            tip=block.block_hash, parent=block.header.previous_hash,
            journal_entries=[], expected_journal_seq=0, allocation_delta={},
            expected_epoch=db.shrink_mapping_epoch(), journal_head=None,
            allocator_digest="0:test", plan_id=plan.plan_id,
            plan_json=plan.to_json(), block=block,
            rule_outcomes=result.rule_outcomes,
        )
        db.set_chain_state_value("canonical_head_hash", block.block_hash)
        db.set_chain_state_value("canonical_head_number",
                                 str(block.header.block_number))

        container = types.SimpleNamespace(db=db)
        response = json.loads(gettxstatus.execute(
            f"gettxstatus {tx_hash}", container
        ))
        assert response["status"] == "ok", response
        recorded = response["data"]["rule_outcome"]
        assert recorded["revision_taken"] is True
        assert recorded["spec_revision"] == 1
        assert recorded["spec_revision_before"] == 0
        assert recorded["path"] == "shared"
    finally:
        session.dispose()
        sender_policy.set_evaluator("apply", None)

BENCH_RULES = [
    f"always ( o26[t]:bv[24] = {{ {value} }}:bv[24] )."
    for value in range(1, 17)
]


def test_rebuild_time_by_journal_length(temp_database):
    """Print measured read costs at 1, 4 and 16 committed revisions.

    This is evidence for the design, not a latency assertion: a loaded CI
    runner is not a node. The deadline test covers the refusal path.
    """
    rows, _live_text, plan = _record(BENCH_RULES)
    _commit(temp_database, rows, plan, [1] * len(BENCH_RULES))

    import tau_rules_view

    measured = []
    for height in (1, 4, 16):
        with tau_rules_view._SPEC_CACHE_LOCK:
            tau_rules_view._SPEC_CACHE.clear()
        view = active_rules_view(height=height)
        measured.append({
            "height": height,
            "journal_entries": height,
            "rebuild_ms": view["running_spec"]["rebuild_ms"],
        })
    print("ACTIVE_RULES_BENCH " + json.dumps(measured, sort_keys=True))
    assert [row["journal_entries"] for row in measured] == [1, 4, 16]


def test_the_engine_prints_a_guarded_alternative(temp_database):
    """A guarded later rule can make the engine print a disjunction of branches."""
    rows, live_text, plan = _record([PROBE_GUARD_BASE, PROBE_GUARDED])
    assert "o26[t]:bv[24] = { 7 }" in live_text
    assert "o26[t]:bv[24] = { 3 }" in live_text
    assert "||" in live_text

    _commit(temp_database, rows, plan, [1, 1])
    view = active_rules_view()
    assert view["running_spec"]["text"] == live_text
    units = view["running_spec"]["units"]
    alternative = next(
        unit for unit in units
        if "||" in unit["text"] and "o26[t]" in unit["text"]
    )
    assert alternative["status"] == "in_force"
    assert alternative["owner"] is None
    assert alternative["index"] in view["running_spec"]["unmatched"]
    assert view["units_complete"] is False
