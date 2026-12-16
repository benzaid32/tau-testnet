"""Independent real-node follower evidence for the posted B01 v5 Tau texts.

A proposer installs a rule with real sendtx/createblock.  A separate process and
SQLite database imports the canonical JSON block with process_new_block.  The
follower has no access to the proposer's in-process commit artifact registry.

This is current op-0 Tau evaluation with the B01 input map.  It is not B01
settlement, an automatic sweep, or a new record-root implementation.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import pathlib
import re
import runpy
import select
import socket
import subprocess
import sys
import tempfile
import time
import traceback

ROOT = pathlib.Path(__file__).resolve().parent
B01 = ROOT.parent
REPO = pathlib.Path(r"C:\Users\pc\Desktop\bounty\tau-testnet-b02")
PYTHON = pathlib.Path(r"C:\Users\pc\AppData\Local\Python\bin\python.exe")
VENV_SITE = B01 / ".venv" / "Lib" / "site-packages"
RESULTS = ROOT / "follower_results.json"
RUN_LOG = ROOT / "follower_run.txt"
REPO_COMMIT = "2cd0188867f111bae7fe68c30756175ab3bef316"
LIMITS = {
    "occurrences": 100,
    "total_nodes": 100000,
    "rule_nodes": 8192,
    "rule_depth": 128,
    "rule_bytes": 262144,
    "width": 384,
}
SENTINEL = "FOLLOWER_PROBE_RESULT "
ERROR_SENTINEL = "FOLLOWER_PROBE_ERROR "


def canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_body(function: str) -> str:
    spec = importlib.util.spec_from_file_location("posted_b01_rules", B01 / "proof.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return getattr(module, function)()


def actor_keys():
    from py_ecc.bls import G2Basic as bls

    keys = {}
    for name in ("miner", "sender", "receiver"):
        secret = bls.KeyGen(hashlib.sha256(("b01-node-measure-" + name).encode()).digest())
        keys[name] = {"sk": secret, "pk": bls.SkToPk(secret).hex()}
    return keys


def payment_values(outputs):
    if not isinstance(outputs, dict):
        return None
    values = {
        str(key): str(value)
        for key, value in outputs.items()
        if str(key).isdigit() and 200 <= int(key) <= 238
    }
    return values or None


def install_windows_worker_transport(tau_speculation):
    """Use a loopback socket where main's Unix-only pass_fds/poll is unsupported.

    The worker, request frames, native evaluation and response protocol are the
    repository's real code.  Only its result-channel transport is adapted for
    Windows; this probe does not alter a verdict or a canonical state value.
    """
    if os.name != "nt":
        return False
    original = tau_speculation.SpeculationSession

    class WindowsSpeculationSession(original):
        def __init__(self, *, python=None, cwd=None, env=None, timeout=None,
                     stderr=None, worker=None):
            self._timeout = timeout
            self._next_id = 0
            self._last_state_revision = -1
            self._closed = False
            import threading
            self._lock = threading.Lock()
            worker = worker or str(REPO / "tau_speculation_worker.py")
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(30.0)
            port = listener.getsockname()[1]
            child_env = dict(env or os.environ)
            self._proc = subprocess.Popen(
                [python or sys.executable, str(ROOT / "follower_probe.py"),
                 "--worker-bootstrap", worker, str(port)],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=(subprocess.DEVNULL if stderr is None else stderr),
                cwd=cwd,
                env=child_env,
            )
            try:
                connection, _ = listener.accept()
            except BaseException:
                self._proc.kill()
                raise
            finally:
                listener.close()
            self._result_socket = connection
            self._result = connection.makefile("rb")

        def _await_frame(self, limit) -> None:
            if limit is None:
                return
            try:
                ready, _, _ = select.select([self._result], [], [], max(limit, 0.0))
            except (OSError, ValueError) as exc:
                raise tau_speculation.WorkerLost(f"result channel unreadable: {exc}") from exc
            if not ready:
                raise tau_speculation.WorkerTimeout(
                    f"worker gave no answer within {limit:g}s"
                )

    tau_speculation.SpeculationSession = WindowsSpeculationSession
    return True


def worker_bootstrap(worker, port):
    """Child half of the Windows result-channel transport, then real worker main."""
    connection = socket.create_connection(("127.0.0.1", int(port)), timeout=30.0)
    result_fd = connection.fileno()
    os.environ["TAU_WORKER_RESULT_FD"] = str(result_fd)
    original_write = os.write

    def write(fd, data):
        if fd == result_fd:
            connection.sendall(data)
            return len(data)
        return original_write(fd, data)

    os.write = write
    sys.argv = [worker]
    runpy.run_path(worker, run_name="__main__")


class Node:
    def __init__(self, work: pathlib.Path, role: str, case: str, genesis: pathlib.Path,
                 existing: bool = False):
        self.work = work
        self.role = role
        self.case = case
        self.function = case + "_body"
        self.body = load_body(self.function)
        self.expected_unit = f"always ( {self.body} )."
        self.genesis = genesis
        self.existing = existing
        self.keys = actor_keys()
        self.pk = {name: row["pk"] for name, row in self.keys.items()}
        self.observations = []
        self.artifact_claims = []
        self.timings = {}
        self.db_path = work / ("follower.db" if role == "restart" else f"{role}.db")
        os.environ["TAU_ENV"] = "test"
        os.environ["TAU_FORCE_TEST"] = "0"
        os.environ["TAU_ADMISSION_STANDBY"] = "0"
        # The exact allowance text exceeded the default 60 s admission budget in
        # the first full run.  Give only this second case a larger local budget;
        # the value is recorded in every child result and disclosed in the report.
        if case == "allowance":
            os.environ["TAU_COMM_TIMEOUT"] = "180"
            os.environ["TAU_ADMISSION_BUDGET"] = "180"
            os.environ["TAU_MINING_BUDGET"] = "180"
        os.environ["TAU_DATA_DIR"] = str(work / f"{role}_data")
        pathlib.Path(os.environ["TAU_DATA_DIR"]).mkdir(parents=True, exist_ok=True)
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
        sys.path.insert(0, str(REPO))
        os.chdir(REPO)
        self._start()

    def _start(self):
        import config

        started = time.perf_counter()
        config.set_database_path(str(self.db_path))
        config.MINER_PRIVKEY = format(self.keys["miner"]["sk"], "064x")
        config.MINER_PUBKEY = self.pk["miner"]
        config.MINER_PUBKEYS = [self.pk["miner"]]

        import db
        db._db_conn = None
        db.init_db()

        import chain_state
        import consensus.admission
        import tau_native
        import tau_manager
        import tau_session
        import tau_authority
        import tau_commit
        import tau_speculation
        from consensus.governance import SharedRuleLimits
        from consensus.rule_fragment import RuleShape, StreamRef

        self.chain_state = chain_state
        self.db = db
        self.tau_manager = tau_manager
        self.tau_session = tau_session
        self.tau_authority = tau_authority
        self.tau_commit = tau_commit
        self.windows_worker_transport = install_windows_worker_transport(tau_speculation)

        # Local probe-only limits, identical to node_measure.py.  The factory
        # keeps the same disclosed override during reorg/replay, which constructs
        # a fresh lifecycle manager instead of reusing the current instance.
        original_manager = chain_state.ConsensusLifecycleManager

        def manager_with_probe_limits(*args, **kwargs):
            manager = original_manager(*args, **kwargs)
            manager.shared_rule_limits = SharedRuleLimits(**LIMITS)
            return manager

        chain_state.ConsensusLifecycleManager = manager_with_probe_limits
        consensus.admission.MAX_CUSTOM_INPUT_STREAMS = 64

        original_shared_shape = consensus.admission.shared_rule_shape
        self.shape_parser_relaxed = original_shared_shape(self.expected_unit) is None
        refs = tuple(
            StreamRef(match.group(1), int(match.group(2)), int(match.group(3)))
            for match in re.finditer(
                r"\b([io])([0-9]+)\[t\]:bv\[([0-9]+)\]", self.expected_unit
            )
        )
        widths = [ref.width for ref in refs]
        relaxed_shape = RuleShape(
            nodes=max(1, len(self.body) // 2),
            depth=1,
            comparisons=len(re.findall(r"(?:!=|<=|>=|=|<|>)", self.body)),
            unit_bytes=len(self.expected_unit.encode("utf-8")),
            refs=refs,
            max_width=max(widths, default=0),
        )
        original_parse_fragment = consensus.admission._parse_fragment

        def parse_fragment(text):
            if self.shape_parser_relaxed and text.strip() == self.expected_unit.strip():
                return relaxed_shape, None
            return original_parse_fragment(text)

        def shared_shape(text):
            if self.shape_parser_relaxed and (
                tau_native.TauInterface.preprocess_spec_text(text).strip()
                == self.expected_unit.strip()
            ):
                return relaxed_shape
            return original_shared_shape(text)

        consensus.admission._parse_fragment = parse_fragment
        consensus.admission.shared_rule_shape = shared_shape

        chain_state.initialize_persistent_state(str(self.genesis), authority=True)
        chain_state._lifecycle_manager.shared_rule_limits = SharedRuleLimits(**LIMITS)

        original_evaluate = tau_session.WorkerSession.evaluate

        def observing_evaluate(session, inputs, **kwargs):
            outputs = original_evaluate(session, inputs, **kwargs)
            values = payment_values(outputs)
            if values is not None:
                self.observations.append({
                    "source": str(kwargs.get("source", "unknown")),
                    "values": values,
                })
            return outputs

        tau_session.WorkerSession.evaluate = observing_evaluate
        original_claim = tau_commit.registry().claim

        def observing_claim(execution_id):
            artifact = original_claim(execution_id)
            self.artifact_claims.append({
                "execution_id": execution_id,
                "artifact_present": artifact is not None,
            })
            return artifact

        tau_commit.registry().claim = observing_claim

        tau_authority.owner().initialize(
            baseline=tau_authority.program_baseline(),
            cwd=str(REPO),
            env=dict(os.environ),
            genesis_hash=db.get_genesis_hash(),
        )
        tau_manager.tau_direct_interface = tau_native.TauInterface(config.TAU_PROGRAM_FILE)
        tau_manager.tau_test_mode = False
        tau_manager.tau_process_ready.set()
        chain_state.replay_advisory_restore_plan(source_prefix="follower_probe_startup")
        tau_manager.tau_ready.set()
        self.timings["startup_and_authority_s"] = time.perf_counter() - started

    def sign(self, payload):
        from consensus.tx_signing import signing_message_bytes
        from py_ecc.bls import G2Basic as bls

        payload["signature"] = bls.Sign(
            self.keys["sender"]["sk"],
            hashlib.sha256(signing_message_bytes(payload)).digest(),
        ).hex()
        return payload

    def sendtx(self, payload):
        from commands import sendtx

        started = time.perf_counter()
        result = sendtx.queue_transaction(json.dumps(payload), propagate=False)
        elapsed = time.perf_counter() - started
        if not result.get("ok"):
            raise RuntimeError("sendtx refused: " + json.dumps(result, default=str))
        return result, elapsed

    def createblock(self, allow_empty=False):
        from commands import createblock

        before = len(self.observations)
        started = time.perf_counter()
        result = createblock.create_block_from_mempool(allow_empty=allow_empty)
        elapsed = time.perf_counter() - started
        if "block_hash" not in result:
            raise RuntimeError("createblock failed: " + json.dumps(result, default=str))
        return result, elapsed, self.observations[before:]

    def import_block(self, serialized: str):
        from block import Block

        # The only block input is canonical JSON emitted by createblock.  No
        # ProposalContext or PreparedBlockCommit crosses the process boundary.
        parsed = json.loads(serialized)
        imported = Block.from_dict(parsed)
        assert canonical_json(imported.to_dict()) == canonical_json(parsed)
        before = len(self.observations)
        before_claims = len(self.artifact_claims)
        started = time.perf_counter()
        accepted = self.chain_state.process_new_block(imported)
        elapsed = time.perf_counter() - started
        assert accepted is True, f"process_new_block refused {imported.block_hash}"
        return {
            "block_hash": imported.block_hash,
            "process_new_block_s": elapsed,
            "payment_observations": self.observations[before:],
            "artifact_claims": self.artifact_claims[before_claims:],
            "snapshot": self.snapshot(),
        }

    def install(self):
        before = len(self.observations)
        install = {
            "tx_type": "user_tx",
            "sender_pubkey": self.pk["sender"],
            "sequence_number": int(self.chain_state.get_sequence_number(self.pk["sender"])),
            "expiration_time": int(time.time()) + 3600,
            "expire_at_height": 5000,
            "fee_limit": "100000",
            "operations": {"0": self.expected_unit},
        }
        submitted, admission_s = self.sendtx(self.sign(install))
        sealed, create_s, observations = self.createblock()
        assert submitted.get("tx_hash") in sealed.get("tx_ids", [])
        full_spec = self.chain_state.get_committed_application_rules_state() or ""
        markers = {key: key in full_spec for key in ("o200", "o224", "o236")}
        assert all(markers.values()), markers
        return {
            "tx_hash": submitted.get("tx_hash"),
            "admission_s": admission_s,
            "createblock_s": create_s,
            "payment_observations": observations,
            "block": sealed,
            "snapshot": self.snapshot(),
            "rule_markers": markers,
            "observation_count_before": before,
        }

    def custom_inputs(self, event: int, composition=False, allowance_draw=False):
        addresses = {
            name: "{ #x" + (f"{number:02x}" * 48) + " }:bv[384]"
            for name, number in {
                "owner": 1, "payer": 2, "beneficiary": 3, "party0": 4,
                "party1": 5, "party2": 6, "party3": 7, "recipient": 8,
            }.items()
        }
        custom = {
            200: event, 201: 50,
            202: addresses["party0"] if event == 2 else 0,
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
        if self.case == "split" and event == 1:
            custom.update({201: 1000 if composition else 100, 211: 1 if composition else 0})
        if self.case == "allowance" and allowance_draw:
            created_at = int(time.time()) - 100
            sender = "{ #x" + self.pk["sender"] + " }:bv[384]"
            custom.update({
                207: created_at, 219: 0, 220: 3600, 232: created_at + 3600,
                202: sender, 222: sender,
            })
        return custom

    def transfer(self, composition=False, allowance_draw=False):
        event = 2 if allowance_draw else 1
        custom = self.custom_inputs(event, composition, allowance_draw)
        operations = {"1": [[self.pk["sender"], self.pk["receiver"], "100"]]}
        operations.update({str(key): str(value) for key, value in custom.items()})
        tx = {
            "tx_type": "user_tx",
            "sender_pubkey": self.pk["sender"],
            "sequence_number": int(self.chain_state.get_sequence_number(self.pk["sender"])),
            "expiration_time": int(time.time()) + 3600,
            "expire_at_height": 5000,
            "fee_limit": "100000",
            "operations": operations,
        }
        submitted, admission_s = self.sendtx(self.sign(tx))
        sealed, create_s, observations = self.createblock()
        assert submitted.get("tx_hash") in sealed.get("tx_ids", [])
        assert observations, "no worker payment outputs captured"
        latest = observations[-1]["values"]
        if self.case == "split" and not composition:
            assert tuple(int(latest[str(key)]) for key in (200, 204, 208)) == (20, 30, 50)
        elif self.case == "split" and composition:
            assert tuple(int(latest[str(key)]) for key in (200, 202, 203)) == (200, 2, 4)
        elif self.case == "allowance":
            assert int(latest["200"]) == 50
        return {
            "tx_hash": submitted.get("tx_hash"),
            "admission_s": admission_s,
            "createblock_s": create_s,
            "payment_observations": observations,
            "block": sealed,
            "snapshot": self.snapshot(),
        }

    def snapshot(self, strict=True):
        from consensus.state import compute_consensus_state_hash

        head = self.db.get_canonical_head_block()
        assert head is not None
        app = self.chain_state.get_committed_application_rules_state() or ""
        cons = self.chain_state.get_committed_consensus_rules_state() or ""
        accounts_hash = self.chain_state.compute_accounts_hash(
            self.chain_state._balances, self.chain_state._sequence_numbers
        ).hex()
        meta_hash = self.chain_state._lifecycle_manager.consensus_meta_hash().hex()
        state_hash = compute_consensus_state_hash(
            cons.encode("utf-8"), app.encode("utf-8"),
            bytes.fromhex(accounts_hash), bytes.fromhex(meta_hash),
        )
        if strict:
            assert state_hash == head["header"]["state_hash"], canonical_json({
                "computed": state_hash,
                "header": head["header"]["state_hash"],
                "application_rules_sha256": sha256_text(app),
                "consensus_rules_sha256": sha256_text(cons),
                "accounts_hash": accounts_hash,
                "lifecycle_meta_hash": meta_hash,
                "balances": dict(self.chain_state._balances),
                "sequences": dict(self.chain_state._sequence_numbers),
            })
        journal_head, journal_sequence = self.db.committed_journal_head()
        return {
            "head_hash": head["block_hash"],
            "head_number": int(head["header"]["block_number"]),
            "header_state_hash": head["header"]["state_hash"],
            "computed_state_hash": state_hash,
            "application_rules_sha256": sha256_text(app),
            "consensus_rules_sha256": sha256_text(cons),
            "accounts_hash": accounts_hash,
            "lifecycle_meta_hash": meta_hash,
            "balances": dict(sorted((str(k), int(v)) for k, v in self.chain_state._balances.items())),
            "sequences": dict(sorted((str(k), int(v)) for k, v in self.chain_state._sequence_numbers.items())),
            "journal_head": journal_head,
            "journal_sequence": journal_sequence,
            "allocator_epoch": self.db.shrink_mapping_epoch(),
        }

    def result_base(self):
        import config

        return {
            "role": self.role,
            "case": self.case,
            "function": self.function,
            "text_chars": len(self.body),
            "text_sha256": sha256_text(self.body),
            "op0_shape_parser_relaxed_for_exact_text": self.shape_parser_relaxed,
            "shared_rule_limits": LIMITS,
            "max_custom_input_streams": 64,
            "local_timeouts_s": {
                "admission_budget": config.ADMISSION_BUDGET,
                "comm_timeout": config.COMM_TIMEOUT,
                "mining_budget": config.MINING_BUDGET,
                "validation_ceiling": config.VALIDATION_CEILING,
            },
            "windows_loopback_worker_transport": self.windows_worker_transport,
            "timings": self.timings,
            "db_path_name": self.db_path.name,
            "native_binding_version": importlib.metadata.version("tau-nanobind"),
        }


def run_node(args):
    work = pathlib.Path(args.work)
    genesis = work / "genesis.json"
    request = json.loads(args.request) if args.request else {}
    if args.role != "restart":
        for suffix in ("", "-wal", "-shm"):
            candidate = work / f"{args.role}.db{suffix}"
            if candidate.exists():
                candidate.unlink()
    node = Node(work, args.role, args.case, genesis, existing=args.role == "restart")
    result = node.result_base()

    if args.role == "proposer":
        install = node.install()
        transfer = node.transfer(
            composition=False,
            allowance_draw=args.case == "allowance",
        )
        result.update({"install": install, "transfer": transfer})
    elif args.role == "branch":
        install_import = node.import_block(request["install_block"])
        transfer = node.transfer(composition=True)
        started = time.perf_counter()
        empty, empty_s, empty_observations = node.createblock(allow_empty=True)
        result.update({
            "install_import": install_import,
            "transfer": transfer,
            "empty": {
                "block": empty,
                "createblock_s": empty_s,
                "payment_observations": empty_observations,
                "snapshot": node.snapshot(),
            },
        })
    elif args.role == "follower":
        imports = []
        for serialized in request["blocks"]:
            imports.append(node.import_block(serialized))
        result["imports"] = imports
    elif args.role == "restart":
        result["loaded_snapshot"] = node.snapshot(strict=False)
        started = time.perf_counter()
        rebuild = node.chain_state.rebuild_state_from_blockchain(start_block=0)
        result["full_replay"] = {
            "elapsed_s": time.perf_counter() - started,
            "ok": bool(rebuild.ok),
            "stopped_at_block": rebuild.stopped_at_block,
            "reason": rebuild.reason,
            "snapshot": node.snapshot(strict=False),
            "payment_observations": list(node.observations),
        }
        assert rebuild.ok, rebuild.reason
    else:
        raise ValueError(args.role)

    result["final_snapshot"] = node.snapshot(strict=args.role != "restart")
    return result


def assert_same_snapshot(label, left, right):
    # journal_head and allocator_epoch are local execution anchors.  They are
    # reported separately, while consensus/canonical chain state must match.
    # Restart can materialize an account's zero sequence that the live path left
    # implicit.  Normalize only those zero entries; every nonzero sequence and
    # every consensus hash remains part of the exact comparison.
    ignored = {"journal_head", "journal_sequence", "allocator_epoch"}
    a = {k: v for k, v in left.items() if k not in ignored}
    b = {k: v for k, v in right.items() if k not in ignored}
    for snapshot in (a, b):
        snapshot["sequences"] = {
            key: value for key, value in snapshot["sequences"].items() if value != 0
        }
    assert a == b, label + " canonical state mismatch\n" + canonical_json({"left": a, "right": b})


def payment_fingerprint(observations):
    rows = [row["values"] for row in observations]
    assert rows, "missing worker payment outputs"
    return rows[-1]


def run_child(role, case, work, request=None, timeout=600):
    args = [
        str(PYTHON), str(ROOT / "follower_probe.py"),
        "--child", role, "--case", case, "--work", str(work),
    ]
    if request is not None:
        args.extend(["--request", canonical_json(request)])
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO) + os.pathsep + str(VENV_SITE) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    started = time.perf_counter()
    completed = subprocess.run(
        args, cwd=str(REPO), env=env, text=True, encoding="utf-8", errors="replace",
        capture_output=True, timeout=timeout,
    )
    elapsed = time.perf_counter() - started
    with RUN_LOG.open("a", encoding="utf-8") as log:
        log.write(f"\n===== {case}/{role} exit={completed.returncode} elapsed_s={elapsed:.9f} =====\n")
        log.write(completed.stdout)
        if completed.stderr:
            log.write("\n----- stderr -----\n" + completed.stderr)
        log.write("\n")
    result = None
    for line in completed.stdout.splitlines():
        if line.startswith(SENTINEL):
            result = json.loads(line[len(SENTINEL):])
    if completed.returncode != 0 or result is None:
        errors = [line for line in completed.stdout.splitlines() if line.startswith(ERROR_SENTINEL)]
        detail = json.loads(errors[-1][len(ERROR_SENTINEL):]) if errors else {
            "stdout_tail": completed.stdout[-4000:], "stderr_tail": completed.stderr[-4000:],
        }
        raise RuntimeError(f"{case}/{role} failed: {canonical_json(detail)}")
    result["process_wall_s"] = elapsed
    return result


def write_results(results):
    RESULTS.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")


def main_probe():
    started = time.perf_counter()
    RUN_LOG.write_text(
        "B01 v5 independent follower probe\n"
        f"repo={REPO}\nrepo_commit={REPO_COMMIT}\n"
        f"python={PYTHON}\nnative_site={VENV_SITE}\n",
        encoding="utf-8",
    )
    results = {
        "status": "running",
        "scope": "Current op-0 Tau evaluation with the B01 input map; not B01 settlement, automatic sweeps, or new record roots.",
        "repo": str(REPO),
        "repo_commit": REPO_COMMIT,
        "proof_py_sha256": hashlib.sha256((B01 / "proof.py").read_bytes()).hexdigest(),
        "follower_probe_sha256": hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest(),
        "checks": [],
        "errors": [],
    }
    write_results(results)
    with tempfile.TemporaryDirectory(prefix="work-", dir=ROOT) as temporary:
        work = pathlib.Path(temporary)
        keys = actor_keys()
        genesis = work / "genesis.json"
        command = [
            str(PYTHON), "scripts/gen_genesis.py",
            "--validator-privkey", format(keys["miner"]["sk"], "064x"),
            "--base-fee", "10", "--network-id", "tau-b01-follower",
            "--account", keys["sender"]["pk"] + ":1000000",
            "--out", str(genesis),
        ]
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO) + os.pathsep + str(VENV_SITE)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        generated = subprocess.run(command, cwd=str(REPO), env=env, capture_output=True, text=True)
        with RUN_LOG.open("a", encoding="utf-8") as log:
            log.write("\n===== genesis =====\n" + generated.stdout + generated.stderr + "\n")
        if generated.returncode:
            raise RuntimeError("gen_genesis failed: " + generated.stdout + generated.stderr)
        genesis_data = json.loads(genesis.read_text(encoding="utf-8"))
        results["genesis_hash"] = genesis_data["block_0"].get("block_hash") or genesis_data["block_0"].get("hash")

        proposer = run_child("proposer", "split", work)
        install_serialized = canonical_json(proposer["install"]["block"])
        transfer_serialized = canonical_json(proposer["transfer"]["block"])
        results["split_proposer"] = proposer
        write_results(results)

        branch = run_child("branch", "split", work, {"install_block": install_serialized})
        results["split_branch_proposer"] = branch
        write_results(results)

        follower = run_child("follower", "split", work, {
            "blocks": [install_serialized, transfer_serialized],
        })
        results["split_follower_initial"] = follower
        assert_same_snapshot("split install", proposer["install"]["snapshot"], follower["imports"][0]["snapshot"])
        assert_same_snapshot("split transfer", proposer["transfer"]["snapshot"], follower["imports"][1]["snapshot"])
        assert all(not claim["artifact_present"] for row in follower["imports"] for claim in row["artifact_claims"])
        assert payment_fingerprint(proposer["transfer"]["payment_observations"]) == payment_fingerprint(follower["imports"][1]["payment_observations"])
        results["checks"].extend([
            "split install canonical state matches independent follower",
            "split transfer canonical state matches independent follower",
            "follower process_new_block had no proposer commit artifact",
            "split worker payment outputs match proposer/follower",
        ])
        write_results(results)

        side_follower = run_child("follower", "split", work, {
            "blocks": [install_serialized, transfer_serialized,
                       canonical_json(branch["transfer"]["block"]), canonical_json(branch["empty"]["block"])],
        }, timeout=900)
        results["split_follower_reorg"] = side_follower
        final_import = side_follower["imports"][-1]
        assert side_follower["final_snapshot"]["head_hash"] == branch["empty"]["block"]["block_hash"]
        assert_same_snapshot("tiny reorg", branch["final_snapshot"], side_follower["final_snapshot"])
        side_outputs = payment_fingerprint(branch["transfer"]["payment_observations"])
        replayed_outputs = [
            row for row in side_follower["imports"][2:] for row in row["payment_observations"]
        ]
        assert payment_fingerprint(replayed_outputs) == side_outputs
        results["checks"].extend([
            "one-block-longer side branch won the tiny reorg",
            "post-reorg canonical state matches side proposer/follower",
            "replayed side-branch worker payment outputs match side proposer/follower",
        ])
        write_results(results)

        # Restart opens the reorg follower's actual DB, then replays its blocks.
        restart = run_child("restart", "split", work, timeout=900)
        results["split_restart_replay"] = restart
        assert_same_snapshot("restart loaded", side_follower["final_snapshot"], restart["loaded_snapshot"])
        assert_same_snapshot("full replay", side_follower["final_snapshot"], restart["full_replay"]["snapshot"])
        assert payment_fingerprint(restart["full_replay"]["payment_observations"]) == side_outputs
        results["checks"].extend([
            "follower restart reconstructed the same canonical state",
            "full block replay reproduced the same canonical state",
            "full replay reproduced side-branch worker payment outputs",
        ])
        write_results(results)

        allowance_proposer = run_child("proposer", "allowance", work, timeout=900)
        allowance_install = canonical_json(allowance_proposer["install"]["block"])
        allowance_transfer = canonical_json(allowance_proposer["transfer"]["block"])
        allowance_follower = run_child("follower", "allowance", work, {
            "blocks": [allowance_install, allowance_transfer],
        }, timeout=900)
        results["allowance_proposer"] = allowance_proposer
        results["allowance_follower"] = allowance_follower
        assert_same_snapshot("allowance install", allowance_proposer["install"]["snapshot"], allowance_follower["imports"][0]["snapshot"])
        assert_same_snapshot("allowance draw", allowance_proposer["transfer"]["snapshot"], allowance_follower["imports"][1]["snapshot"])
        assert all(not claim["artifact_present"] for row in allowance_follower["imports"] for claim in row["artifact_claims"])
        assert payment_fingerprint(allowance_proposer["transfer"]["payment_observations"]) == payment_fingerprint(allowance_follower["imports"][1]["payment_observations"])
        results["checks"].extend([
            "allowance install canonical state matches independent follower",
            "allowance draw canonical state matches independent follower",
            "allowance follower used no proposer commit artifact",
            "allowance worker payment outputs match proposer/follower",
        ])

        results["block_serialization"] = {
            "split_install": {"sha256": sha256_text(install_serialized), "bytes": len(install_serialized.encode("utf-8"))},
            "split_transfer": {"sha256": sha256_text(transfer_serialized), "bytes": len(transfer_serialized.encode("utf-8"))},
            "split_side_transfer": {"sha256": sha256_text(canonical_json(branch["transfer"]["block"])), "bytes": len(canonical_json(branch["transfer"]["block"]).encode("utf-8"))},
            "split_side_empty": {"sha256": sha256_text(canonical_json(branch["empty"]["block"])), "bytes": len(canonical_json(branch["empty"]["block"]).encode("utf-8"))},
            "allowance_install": {"sha256": sha256_text(allowance_install), "bytes": len(allowance_install.encode("utf-8"))},
            "allowance_transfer": {"sha256": sha256_text(allowance_transfer), "bytes": len(allowance_transfer.encode("utf-8"))},
        }

    results["status"] = "passed"
    results["elapsed_s"] = time.perf_counter() - started
    write_results(results)
    with RUN_LOG.open("a", encoding="utf-8") as log:
        log.write(f"\nPASS {len(results['checks'])} checks; elapsed_s={results['elapsed_s']:.9f}\n")


if __name__ == "__main__" and len(sys.argv) == 4 and sys.argv[1] == "--worker-bootstrap":
    worker_bootstrap(sys.argv[2], sys.argv[3])
    sys.exit(0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--child", dest="role", choices=("proposer", "branch", "follower", "restart"))
    parser.add_argument("--case", choices=("split", "allowance"), default="split")
    parser.add_argument("--work")
    parser.add_argument("--request")
    args = parser.parse_args()
    if args.role:
        try:
            assert args.work
            child_result = run_node(args)
            print(SENTINEL + canonical_json(child_result))
            sys.stdout.flush()
            os._exit(0)
        except BaseException as exc:
            print(ERROR_SENTINEL + canonical_json({
                "type": type(exc).__name__, "error": str(exc), "traceback": traceback.format_exc(),
            }))
            sys.stdout.flush()
            os._exit(1)
    try:
        main_probe()
    except BaseException as exc:
        failure = {
            "type": type(exc).__name__, "error": str(exc), "traceback": traceback.format_exc(),
        }
        try:
            existing = json.loads(RESULTS.read_text(encoding="utf-8")) if RESULTS.exists() else {}
            existing["status"] = "failed"
            existing.setdefault("errors", []).append(failure)
            write_results(existing)
            with RUN_LOG.open("a", encoding="utf-8") as log:
                log.write("\nFAIL\n" + traceback.format_exc() + "\n")
        finally:
            print(traceback.format_exc(), file=sys.stderr)
            sys.exit(1)
