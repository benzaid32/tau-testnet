"""Measure a B01 Tau rule inside real sendtx and createblock paths.

The host's ordinary transfer is applied. B01 legs are only Tau outputs in this
probe; this script does not claim to implement their host-side application.
One process per rule avoids native interpreter teardown issues.
"""

import argparse
import calendar
import datetime
import hashlib
import importlib.util
import json
import logging
import os
import pathlib
import re
import statistics
import subprocess
import sys
import time

os.environ["TAU_ENV"] = "test"
os.environ["TAU_FORCE_TEST"] = "0"

from py_ecc.bls import G2Basic as bls

ROOT = pathlib.Path(__file__).resolve().parent
REPO = ROOT / "repo"
sys.path.insert(0, str(REPO))
os.chdir(REPO)


def load_body(module_path, function):
    spec = importlib.util.spec_from_file_location("measured_rule", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return getattr(module, function)()


def summary(samples):
    ordered = sorted(samples)
    return {
        "count": len(samples),
        "median_s": statistics.median(samples),
        "p95_s": ordered[max(0, (95 * len(ordered) + 99) // 100 - 1)],
        "max_s": max(samples),
        "samples_s": samples,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("module")
    parser.add_argument("function")
    parser.add_argument("--repeat", type=int, default=8)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    body = load_body(pathlib.Path(args.module).resolve(), args.function)
    work = ROOT / "node_measure_work"
    work.mkdir(exist_ok=True)
    for old in work.glob("node.db*"):
        old.unlink()

    actors = ("miner", "sender", "receiver")
    keys = {}
    for name in actors:
        sk = bls.KeyGen(hashlib.sha256(("b01-node-measure-" + name).encode()).digest())
        keys[name] = {"sk": sk, "pk": bls.SkToPk(sk).hex()}
    pk = {name: keys[name]["pk"] for name in actors}
    genesis = work / "genesis.json"
    cmd = [
        sys.executable, "scripts/gen_genesis.py",
        "--validator-privkey", format(keys["miner"]["sk"], "064x"),
        "--base-fee", "10", "--network-id", "tau-b01-measure",
        "--account", pk["sender"] + ":1000000", "--out", str(genesis),
    ]
    subprocess.run(cmd, check=True, capture_output=True)

    import config
    config.set_database_path(str(work / "node.db"))
    config.MINER_PRIVKEY = format(keys["miner"]["sk"], "064x")
    config.MINER_PUBKEY = pk["miner"]
    config.MINER_PUBKEYS = [pk["miner"]]
    import db
    db._db_conn = None
    db.init_db()
    import tau_native
    import tau_manager
    import tau_session
    import chain_state
    from commands import createblock, sendtx
    from consensus.tx_signing import signing_message_bytes

    chain_state.load_genesis(str(genesis))
    # This probe carries a B01 rule through the existing op-0 path only to
    # measure real node execution. B01 would use its own install budget.
    from consensus.governance import SharedRuleLimits
    import consensus.admission
    consensus.admission.MAX_CUSTOM_INPUT_STREAMS = 64
    chain_state._lifecycle_manager.shared_rule_limits = SharedRuleLimits(
        occurrences=100, total_nodes=100000, rule_nodes=8192,
        rule_depth=128, rule_bytes=262144, width=384,
    )
    # The existing op-0 fragment parser has no numeric cast or min() syntax.
    # B01 has a separate registry and install screen.  For this measurement,
    # relax only that shape parse for this exact rule; keep every other screen.
    from consensus.rule_fragment import RuleShape, StreamRef
    expected_unit = f"always ( {body} )."
    original_shared_shape = consensus.admission.shared_rule_shape
    shape_parser_relaxed = original_shared_shape(expected_unit) is None
    refs = tuple(
        StreamRef(match.group(1), int(match.group(2)), int(match.group(3)))
        for match in re.finditer(r"\b([io])([0-9]+)\[t\]:bv\[([0-9]+)\]", expected_unit)
    )
    widths = [ref.width for ref in refs]
    relaxed_shape = RuleShape(
        nodes=max(1, len(body) // 2), depth=1,
        comparisons=len(re.findall(r"(?:!=|<=|>=|=|<|>)", body)),
        unit_bytes=len(expected_unit.encode()), refs=refs,
        max_width=max(widths, default=0),
    )
    original_parse_fragment = consensus.admission._parse_fragment
    def parse_fragment(text):
        if shape_parser_relaxed and text.strip() == expected_unit.strip():
            return relaxed_shape, None
        return original_parse_fragment(text)
    def shared_shape(text):
        if shape_parser_relaxed and tau_native.TauInterface.preprocess_spec_text(text).strip() == expected_unit.strip():
            return relaxed_shape
        return original_shared_shape(text)
    consensus.admission._parse_fragment = parse_fragment
    consensus.admission.shared_rule_shape = shared_shape
    tau_manager.tau_direct_interface = tau_native.TauInterface(config.TAU_PROGRAM_FILE)
    tau_manager.tau_test_mode = False
    tau_manager.tau_process_ready.set()
    plan = chain_state.get_tau_restore_plan(use_persisted_state=False)
    chain_state.replay_tau_restore_plan(plan, source_prefix="startup")
    tau_manager.tau_ready.set()

    observed_payment_outputs = []
    original_worker_evaluate = tau_session.WorkerSession.evaluate
    def observing_evaluate(session, input_values, **kwargs):
        outputs = original_worker_evaluate(session, input_values, **kwargs)
        payment_keys = sorted(int(k) for k in outputs if 200 <= int(k) <= 238)
        if payment_keys:
            observed_payment_outputs.append({
                "keys": payment_keys,
                "values": {str(k): str(outputs[k]) for k in payment_keys},
            })
        return outputs
    tau_session.WorkerSession.evaluate = observing_evaluate

    def sign(payload):
        payload["signature"] = bls.Sign(
            keys["sender"]["sk"], hashlib.sha256(signing_message_bytes(payload)).digest(),
        ).hex()
        return payload

    def submit(payload):
        started = time.perf_counter()
        result = sendtx.queue_transaction(json.dumps(payload), propagate=False)
        elapsed = time.perf_counter() - started
        if not result.get("ok"):
            raise RuntimeError("sendtx refused: " + json.dumps(result, default=str))
        return result, elapsed

    def seal():
        started = time.perf_counter()
        result = createblock.create_block_from_mempool()
        elapsed = time.perf_counter() - started
        if "block_hash" not in result:
            raise RuntimeError("createblock failed: " + json.dumps(result, default=str))
        return result, elapsed

    install = {
        "tx_type": "user_tx", "sender_pubkey": pk["sender"],
        "sequence_number": int(chain_state.get_sequence_number(pk["sender"])),
        "expiration_time": int(time.time()) + 3600, "expire_at_height": 5000,
        "fee_limit": "100000", "operations": {"0": f"always ( {body} )."},
    }
    install_tx, install_admission = submit(sign(install))
    install_block, install_block_time = seal()
    install_tx_id = install_tx.get("tx_hash")
    included_installs = [tx for tx in install_block.get("transactions", [])
                         if tx.get("tx_id") == install_tx_id]
    if install_tx_id not in install_block.get("tx_ids", []) and not included_installs:
        raise RuntimeError("rule install was dropped from block: " + json.dumps(install_block, default=str))
    full_spec = chain_state.get_committed_application_rules_state() or ""
    rule_markers = {
        "o200": "o200" in full_spec,
        "o224": "o224" in full_spec,
        "o236": "o236" in full_spec,
    }

    addresses = {name: "{ #x" + (f"{n:02x}" * 48) + " }:bv[384]" for name, n in {
        "owner": 1, "payer": 2, "beneficiary": 3, "party0": 4,
        "party1": 5, "party2": 6, "party3": 7, "recipient": 8,
    }.items()}
    admission_samples = []
    block_samples = []
    events = []
    for index in range(args.repeat):
        event = (1, 2, 3, 4)[index % 4]
        now = datetime.datetime.now(datetime.timezone.utc)
        month_start = datetime.datetime(now.year, now.month, 1, tzinfo=datetime.timezone.utc)
        next_year, next_month = (now.year + 1, 1) if now.month == 12 else (now.year, now.month + 1)
        next_month_start = datetime.datetime(next_year, next_month, 1, tzinfo=datetime.timezone.utc)
        custom = {
            200: event, 201: 50, 202: addresses["party0"] if event == 2 else 0,
            203: addresses["recipient"] if event == 2 else 0,
            204: addresses["owner"], 205: addresses["beneficiary"],
            206: addresses["payer"], 207: 1000, 210: 4, 211: 0,
            214: 0, 216: 0, 218: 50, 219: 0, 220: 100000,
            221: 604800, 222: addresses["party0"], 223: addresses["party1"],
            224: addresses["party2"], 225: addresses["party3"],
            226: 2029000, 227: 16, 228: 31, 229: 1767225600,
            230: 1769904000, 231: 31, 232: 200000,
            234: addresses["owner"], 236: 100000,
        }
        if args.function == "split_body" and event == 1:
            composition = (index // 4) % 2 == 1
            custom.update({201: 1000 if composition else 100, 211: 1 if composition else 0})
        if args.function == "royalty_body" and event == 1:
            custom.update({201: 101, 210: 2000})
        if args.function == "allowance_body" and event in (2, 4):
            created_at = int(time.time()) - 100
            custom.update({
                207: created_at, 219: 0, 220: 3600, 232: created_at + 3600,
                202: "{ #x" + pk["sender"] + " }:bv[384]",
                222: "{ #x" + pk["sender"] + " }:bv[384]",
            })
        if args.function == "rent_body" and event in (3, 4):
            custom.update({
                207: int(month_start.timestamp()), 220: int(month_start.timestamp()) if event == 3 else int(time.time()) + 60,
                226: now.year * 12 + now.month - 1, 227: now.day,
                228: calendar.monthrange(now.year, now.month)[1],
                229: int(month_start.timestamp()), 230: int(next_month_start.timestamp()),
                231: calendar.monthrange(next_year, next_month)[1],
                236: int(month_start.timestamp()),
            })
        operations = {"1": [[pk["sender"], pk["receiver"], "100"]]}
        operations.update({str(k): str(v) for k, v in custom.items()})
        tx = {
            "tx_type": "user_tx", "sender_pubkey": pk["sender"],
            "sequence_number": int(chain_state.get_sequence_number(pk["sender"])),
            "expiration_time": int(time.time()) + 3600, "expire_at_height": 5000,
            "fee_limit": "100000", "operations": operations,
        }
        observations_before = len(observed_payment_outputs)
        submitted, admission_elapsed = submit(sign(tx))
        sealed, block_elapsed = seal()
        event_observations = observed_payment_outputs[observations_before:]
        def output_number(row, stream):
            value = row["values"][str(stream)]
            if value.isdigit():
                return int(value)
            return int(value.split("{", 1)[1].split("}", 1)[0].strip())
        assert event_observations, "no payment outputs captured"
        latest = event_observations[-1]
        if args.function == "split_body" and event == 1:
            if custom[211] == 0:
                assert tuple(output_number(latest, k) for k in (200, 204, 208)) == (20, 30, 50)
            else:
                assert tuple(output_number(latest, k) for k in (200, 202, 203)) == (200, 2, 4)
        if args.function == "allowance_body" and event == 2:
            assert output_number(latest, 200) == 50, latest["values"]
        if args.function == "allowance_body" and event == 4:
            assert output_number(latest, 236) == custom[207] + custom[220]
        if args.function == "rent_body" and event == 3:
            assert output_number(latest, 200) == 50
        if args.function == "rent_body" and event == 4:
            assert output_number(latest, 228) == custom[220]
        if args.function == "royalty_body" and event == 1:
            assert output_number(latest, 200) == 20
        admission_samples.append(admission_elapsed)
        block_samples.append(block_elapsed)
        events.append({
            "event": event, "tx_hash": submitted.get("tx_hash"),
            "block_hash": sealed.get("block_hash"),
            "admission_s": admission_elapsed, "createblock_s": block_elapsed,
            "worker_payment_output_calls": len(event_observations),
            "worker_payment_output_keys": [row["keys"] for row in event_observations],
            "worker_payment_output_values": [row["values"] for row in event_observations],
        })

    result = {
        "function": args.function, "text_chars": len(body),
        "op0_shape_parser_relaxed_for_exact_text": shape_parser_relaxed,
        "rule_markers_in_committed_full_spec": rule_markers,
        "install": {"admission_s": install_admission, "createblock_s": install_block_time,
                    "tx_hash": install_tx.get("tx_hash"), "block_hash": install_block.get("block_hash")},
        "transfer_admission": summary(admission_samples),
        "createblock_including_commit": summary(block_samples),
        "events": events,
        "note": "Real sendtx/createblock rule evaluation and ordinary transfer; B01 leg application is not implemented by this probe.",
    }
    pathlib.Path(args.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print("B01_NODE_RESULT " + json.dumps(result))
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    main()
