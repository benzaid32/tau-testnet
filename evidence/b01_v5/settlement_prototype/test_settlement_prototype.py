"""Checks for the recorded real-node settlement probe.

The expensive native integration run is settlement_probe.py.  These tests check
its raw artifact and source hash.  Set B01_RERUN_SETTLEMENT=1 to regenerate the
artifact through real sendtx/createblock and process_new_block before checking.
"""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "settlement_results.json"
PROBE = ROOT / "settlement_probe.py"


@pytest.fixture(scope="session")
def results():
    if os.environ.get("B01_RERUN_SETTLEMENT") == "1":
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        subprocess.run([sys.executable, str(PROBE)], cwd=ROOT.parents[2],
                       env=env, check=True, timeout=1200)
    data = json.loads(RESULTS.read_text(encoding="utf-8"))
    assert data["status"] == "passed"
    canonical_source = PROBE.read_bytes().replace(b"\r\n", b"\n")
    assert data["script_sha256"] == hashlib.sha256(canonical_source).hexdigest()
    return data


def addresses(results, scenario, names):
    snapshot = results["scenarios"][scenario]["proposer"]["final_snapshot"]
    # Actor public keys are stable across scenarios.  Recover the named keys
    # from expected balance identities without duplicating 48-byte constants.
    import importlib.util
    spec = importlib.util.spec_from_file_location("settlement_probe_for_keys", PROBE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    keys = module.actor_keys()
    return {name: keys[name]["pk"] for name in names}


def balance(snapshot, address):
    return int(snapshot["balances"].get(address, 0))


def test_split_outputs_and_one_fee(results):
    row = results["scenarios"]["split"]["proposer"]
    pk = addresses(results, "split", ("customer", "alice", "a", "b", "c", "miner"))
    snap = row["final_snapshot"]
    assert [balance(snap, pk[name]) for name in ("customer", "alice", "a", "b", "c", "miner")] == [99890, 0, 20, 30, 50, 10]
    workers = [event for event in row["events"] if event["kind"] == "worker"]
    assert len(workers) == 1
    outputs = workers[0]["outputs"]
    assert [int(outputs[str(key)]) for key in (200, 204, 208)] == [20, 30, 50]
    assert not snap["holdings"]


def test_composition_created_draws_and_terminal(results):
    row = results["scenarios"]["composition"]["proposer"]
    pk = addresses(results, "composition", ("customer", "alice", "miner"))
    after_arrival = row["steps"][0]["snapshot"]
    assert balance(after_arrival, pk["alice"]) == 800
    assert balance(after_arrival, pk["miner"]) == 10
    assert len(after_arrival["holdings"]) == 1
    holding = next(iter(after_arrival["holdings"].values()))
    assert holding["principal"] == 200
    assert holding["terminal_recipient"] == pk["alice"]
    assert balance(after_arrival, holding["escrow_account"]) == 200

    after_draws = row["steps"][3]["snapshot"]
    holding = next(iter(after_draws["holdings"].values()))
    assert holding["principal"] == 50
    assert holding["registers"] == [50, 3]
    assert balance(after_draws, pk["alice"]) == 920
    assert balance(after_draws, pk["miner"]) == 40

    final = row["final_snapshot"]
    assert [balance(final, pk[name]) for name in ("customer", "alice", "miner")] == [98990, 970, 40]
    assert not final["holdings"]
    terminal = [event for event in row["events"] if event["kind"] == "terminal"]
    assert len(terminal) == 1
    assert terminal[0]["amount"] == 50
    assert terminal[0]["fee"] == 0
    # Parent + created, then three requests.  The terminal adds no fifth Tau step.
    assert sum(event["kind"] == "worker" for event in row["events"]) == 5


def test_two_payers_have_separate_terminal_returns(results):
    row = results["scenarios"]["two_payers"]["proposer"]
    pk = addresses(results, "two_payers", ("customer", "customer2", "alice", "miner"))
    snap = row["final_snapshot"]
    assert [balance(snap, pk[name]) for name in ("customer", "customer2", "alice", "miner")] == [99190, 99190, 1600, 20]
    returns = [event for event in row["events"] if event["kind"] == "terminal"]
    assert len(returns) == 2
    assert {event["recipient"] for event in returns} == {pk["customer"], pk["customer2"]}
    assert [event["amount"] for event in returns] == [200, 200]
    assert not snap["holdings"]


@pytest.mark.parametrize("scenario", ["refusal", "created_refusal"])
def test_refusals_leave_payment_state_and_fee_untouched(results, scenario):
    row = results["scenarios"][scenario]["proposer"]
    pk = addresses(results, scenario, ("customer", "alice", "miner"))
    snap = row["final_snapshot"]
    assert balance(snap, pk["customer"]) == 100000
    assert balance(snap, pk["alice"]) == 0
    assert balance(snap, pk["miner"]) == 0
    assert int(snap["sequences"].get(pk["customer"], 0)) == 0
    assert not snap["holdings"]
    assert not row["blocks"][0]["tx_ids"]
    refusal = next(event for event in row["events"] if event["kind"] == "refusal")
    assert refusal["reason"]


def test_created_failure_rolls_back_parent_and_created(results):
    row = results["scenarios"]["created_refusal"]["proposer"]
    kinds = [event["kind"] for event in row["events"]]
    assert kinds == ["worker", "worker", "refusal"]
    assert row["events"][0]["event"] == "arrival"
    assert row["events"][1]["event"] == "created"
    assert row["events"][-1]["reason"] == "created step has invalid terminal fields"
    assert not row["final_snapshot"]["holdings"]


def test_independent_process_new_block_followers(results):
    for scenario in ("split", "composition"):
        row = results["scenarios"][scenario]
        proposer = row["proposer"]
        follower = row["follower"]
        keys = ("head_hash", "head_number", "state_hash", "balances", "sequences", "holdings")
        assert {key: follower["final_snapshot"][key] for key in keys} == {key: proposer["final_snapshot"][key] for key in keys}
        assert follower["events"] == proposer["events"]
        assert len(follower["steps"]) == len(proposer["blocks"])
        assert follower["artifact_claims"]
        assert all(not claim["present"] for claim in follower["artifact_claims"])


def test_raw_results_keep_exact_blocks_and_worker_outputs(results):
    assert results["repo_commit"] == "920e551cef6c77c93dd8d82570259a3bf7df28bf"
    assert results["proof_py_sha256"] == "8c40cced2e94bf0eb441476b99df508a3bfc9f1300bf0c444f0c6874ee1f6bde"
    for scenario, row in results["scenarios"].items():
        assert row["proposer"]["blocks"], scenario
        for block in row["proposer"]["blocks"]:
            assert block["block_hash"]
            assert block["header"]["state_hash"]
        for event in row["proposer"]["events"]:
            if event["kind"] == "worker":
                assert set(event["outputs"]) == {str(key) for key in list(range(200, 216)) + [224, 226, 228, 232, 234, 236, 238]}
