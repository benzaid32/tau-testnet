"""Small, disclosed B01 v5 settlement prototype on real node block paths.

This is evidence code, not a B01 implementation.  Static rule books are seeded
out of band.  A hook around TauConsensusEngine.apply evaluates the posted split
and allowance texts in separate real WorkerSession processes, then adjusts the
node's ordinary balance overlay after main has applied its signed transaction.
Holding principal is represented by a deterministic synthetic account in that
same overlay.  A second hook runs the terminal sweep after user transactions.

The proposer uses real sendtx/createblock.  Selected scenarios are imported in
a new process and SQLite DB with process_new_block and no commit artifacts.
Only one signed transaction per block is supported by this prototype hook.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import pathlib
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
REPO = B01.parents[1]
PYTHON = pathlib.Path(sys.executable)
NATIVE_SITE = pathlib.Path(os.environ.get(
    "TAU_NANOBIND_SITE",
    r"C:\Users\pc\Desktop\bounty\b01_v5\.venv\Lib\site-packages",
))
RESULTS = ROOT / "settlement_results.json"
SENTINEL = "B01_SETTLEMENT_RESULT "
ERROR_SENTINEL = "B01_SETTLEMENT_ERROR "
DAY = 86400
WEEK = 604800
DURATION = 30 * DAY
ACTORS = ("miner", "customer", "customer2", "alice", "a", "b", "c", "other")
ACTIVE_NODE = None


def canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def actor_keys():
    from py_ecc.bls import G2Basic as bls

    keys = {}
    for name in ACTORS:
        secret = bls.KeyGen(hashlib.sha256(("b01-settlement-" + name).encode()).digest())
        keys[name] = {"sk": secret, "pk": bls.SkToPk(secret).hex()}
    return keys


def tau_address(pubkey: str) -> str:
    return "{ #x" + pubkey + " }:bv[384]"


def tau_number(value: int, width: int) -> str:
    return "{ " + str(value) + " }:bv[" + str(width) + "]"


def output_number(value) -> int:
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if text.isdigit():
        return int(text)
    body = text.split("{", 1)[1].split("}", 1)[0].strip()
    if body.startswith("#x"):
        return int(body[2:], 16)
    return int(body)


def address_from_output(value) -> str:
    number = output_number(value)
    if not 0 < number < (1 << 384):
        raise PrototypeRefusal("invalid zero or overflowing address")
    return format(number, "096x")


def load_body(function: str) -> str:
    spec = importlib.util.spec_from_file_location("b01_settlement_rules", B01 / "proof.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return getattr(module, function)()


class PrototypeRefusal(Exception):
    pass


def decode_action(outputs):
    expected = set(range(200, 216)) | {224, 226, 228, 232, 234, 236, 238}
    values = {int(key): value for key, value in outputs.items() if 200 <= int(key) <= 238}
    if set(values) != expected:
        raise PrototypeRefusal("incomplete action outputs")
    numbers = {key: output_number(value) for key, value in values.items()}
    for key in range(200, 216, 4):
        if not 0 <= numbers[key] < (1 << 24):
            raise PrototypeRefusal("leg amount outside bv[24]")
    if numbers[234]:
        raise PrototypeRefusal("rule refused event")
    if numbers[232]:
        raise PrototypeRefusal("close is outside this small prototype")
    legs = []
    for index, key in enumerate(range(200, 216, 4)):
        amount = numbers[key]
        recipient_number = numbers[key + 1]
        kind = numbers[key + 2]
        slot = numbers[key + 3]
        if kind == 0:
            if amount or recipient_number or slot:
                raise PrototypeRefusal("unused leg has nonzero fields")
            continue
        if kind not in (1, 2) or amount <= 0:
            raise PrototypeRefusal("invalid leg kind or amount")
        if kind == 1 and slot != 0:
            raise PrototypeRefusal("pay leg has a holding slot")
        if kind == 2 and not 1 <= slot <= 15:
            raise PrototypeRefusal("holding slot outside 1..15")
        legs.append({
            "index": index,
            "amount": amount,
            "recipient": address_from_output(recipient_number),
            "kind": kind,
            "slot": slot,
        })
    return {
        "legs": legs,
        "total": sum(leg["amount"] for leg in legs),
        "reg0": numbers[224],
        "reg1": numbers[226],
        "wake": numbers[228],
        "terminal_at": numbers[236],
        "terminal_recipient": (address_from_output(numbers[238]) if numbers[238] else None),
        "raw": {str(key): str(values[key]) for key in sorted(values)},
    }


def install_windows_worker_transport(tau_speculation):
    """Adapt only main's Unix result-channel transport for this Windows probe."""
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
                [python or sys.executable, str(ROOT / "settlement_probe.py"),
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
                raise tau_speculation.WorkerTimeout(f"worker gave no answer within {limit:g}s")

    tau_speculation.SpeculationSession = WindowsSpeculationSession
    return True


def worker_bootstrap(worker, port):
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


def base_inputs(timestamp, owner, payer, beneficiary):
    return {
        2: "0", 5: str(timestamp), 200: "0", 201: "0", 202: "0", 203: "0",
        204: tau_address(owner), 205: tau_address(beneficiary), 206: tau_address(payer),
        207: str(timestamp), 210: "4", 211: "0", 214: "0", 216: "0",
        218: "50", 219: "0", 220: str(DURATION), 221: str(WEEK),
        222: tau_address(owner), 223: tau_address(owner),
        224: tau_address(owner), 225: tau_address(owner),
        226: "0", 227: "1", 228: "31", 229: "0", 230: "0", 231: "31",
        232: "0", 234: tau_address(owner), 236: "0",
    }


def scenario_rules(node):
    """Return the out-of-band fixture configuration, never an install claim."""
    pk = node.pk
    split_mode = 0 if node.scenario in ("split", "refusal") else 1
    terminal_mode = 1 if node.scenario == "two_payers" else 0
    duration = (1 << 64) - 1 if node.scenario == "created_refusal" else DURATION
    first = pk["alice"] if node.scenario == "refusal" else pk["a"]
    return {
        0: {
            "rule": "split", "owner": pk["alice"], "params": {210: 4, 211: split_mode},
            "parties": {222: first, 223: pk["b"], 224: pk["c"], 225: pk["other"]},
            "registers": [0, 0],
        },
        4: {
            "rule": "allowance", "owner": pk["alice"],
            "params": {210: 4, 211: terminal_mode, 218: 50, 219: 0,
                       220: duration, 221: WEEK},
            "parties": {222: pk["alice"], 223: pk["b"], 224: pk["c"], 225: pk["other"]},
            "registers": [0, 0],
        },
    }


def tx_identifier(tx):
    if tx.get("tx_id"):
        return str(tx["tx_id"])
    from block import compute_tx_hash
    return compute_tx_hash(tx)


def holding_identifier(tx_id, leg_index):
    digest = hashlib.sha256(("B01_SETTLEMENT_PROTOTYPE\0" + tx_id + "\0" + str(leg_index)).encode()).hexdigest()
    return digest + hashlib.sha256(bytes.fromhex(digest)).hexdigest()[:32]


class Node:
    def __init__(self, work, role, scenario, genesis):
        global ACTIVE_NODE
        self.work = work
        self.role = role
        self.scenario = scenario
        self.genesis = genesis
        self.keys = actor_keys()
        self.pk = {name: row["pk"] for name, row in self.keys.items()}
        self.db_path = work / f"{scenario}-{role}.db"
        self.events = []
        self.blocks = []
        self.steps = []
        self.artifact_claims = []
        self.worker_build_s = {}
        os.environ["TAU_ENV"] = "test"
        os.environ["TAU_FORCE_TEST"] = "0"
        os.environ["TAU_ADMISSION_STANDBY"] = "0"
        os.environ["TAU_DATA_DIR"] = str(work / f"{scenario}-{role}-data")
        pathlib.Path(os.environ["TAU_DATA_DIR"]).mkdir(parents=True, exist_ok=True)
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
        sys.path.insert(0, str(REPO))
        os.chdir(REPO)
        self._start()
        ACTIVE_NODE = self

    def _start(self):
        import config
        config.set_database_path(str(self.db_path))
        config.MINER_PRIVKEY = format(self.keys["miner"]["sk"], "064x")
        config.MINER_PUBKEY = self.pk["miner"]
        config.MINER_PUBKEYS = [self.pk["miner"]]

        import db
        db._db_conn = None
        db.init_db()
        import chain_state
        import consensus.admission
        import consensus.engine
        import tau_authority
        import tau_commit
        import tau_manager
        import tau_native
        import tau_session
        import tau_speculation
        from commands import createblock

        self.chain_state = chain_state
        self.db = db
        self.tau_manager = tau_manager
        self.tau_session = tau_session
        self.windows_transport = install_windows_worker_transport(tau_speculation)
        consensus.admission.MAX_CUSTOM_INPUT_STREAMS = 64
        chain_state.initialize_persistent_state(str(self.genesis), authority=True)
        chain_state._lifecycle_manager.prototype_rules = scenario_rules(self)
        chain_state._lifecycle_manager.prototype_holdings = {}
        self.original_release = consensus.engine._release_due_retractables
        self._install_hooks(consensus.engine, createblock)

        original_claim = tau_commit.registry().claim
        def observing_claim(execution_id):
            artifact = original_claim(execution_id)
            self.artifact_claims.append({"execution_id": execution_id, "present": artifact is not None})
            return artifact
        tau_commit.registry().claim = observing_claim

        tau_authority.owner().initialize(
            baseline=tau_authority.program_baseline(), cwd=str(REPO), env=dict(os.environ),
            genesis_hash=db.get_genesis_hash(),
        )
        tau_manager.tau_direct_interface = tau_native.TauInterface(config.TAU_PROGRAM_FILE)
        tau_manager.tau_test_mode = False
        tau_manager.tau_process_ready.set()
        chain_state.replay_advisory_restore_plan(source_prefix="settlement_probe_startup")
        tau_manager.tau_ready.set()

        self.workers = {}
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO) + os.pathsep + str(NATIVE_SITE) + os.pathsep + env.get("PYTHONPATH", "")
        for rule in ("split", "allowance"):
            body = load_body(rule + "_body")
            started = time.perf_counter()
            self.workers[rule] = tau_session.WorkerSession.spawn(
                f"always ( {body} ).", cwd=str(REPO), env=env,
            )
            self.worker_build_s[rule] = time.perf_counter() - started

    def _install_hooks(self, consensus_engine, createblock):
        node = self
        original_apply = consensus_engine.TauConsensusEngine.apply
        original_release = consensus_engine._release_due_retractables
        original_create = createblock.create_block_from_mempool

        def hooked_apply(engine, snapshot, transactions, block_timestamp=None, **kwargs):
            if len(transactions) > 1:
                raise RuntimeError("this small prototype supports at most one signed tx per block")
            plan = None
            refused = None
            target_lifecycle = kwargs.get("target_lifecycle")
            if len(transactions) == 1 and target_lifecycle is not None:
                try:
                    plan = node.preflight(transactions[0], int(block_timestamp or 0), target_lifecycle)
                except PrototypeRefusal as exc:
                    refused = str(exc)
            if refused is not None:
                # Do not run main's signed tx at all: no fee, sequence, balance,
                # lifecycle or evaluator journal effect can leak from a refusal.
                result = original_apply(engine, snapshot, [], block_timestamp, **kwargs)
                tx = transactions[0]
                txid = tx_identifier(tx)
                result.rejected_transactions.append(tx)
                result.receipts[txid] = {
                    "status": "failed", "reason": "b01_prototype_refusal",
                    "detail": refused, "fee_charged": 0, "logs": [refused],
                }
                node.events.append({"kind": "refusal", "tx_id": txid, "reason": refused})
                return result
            result = original_apply(engine, snapshot, transactions, block_timestamp, **kwargs)
            if plan is not None and transactions[0] in result.accepted_transactions:
                node.commit_plan(plan, kwargs["target_balances"], target_lifecycle)
            return result

        def hooked_release(lm, balances, sequences, height, timestamp):
            released = original_release(lm, balances, sequences, height, timestamp)
            node.terminal_sweep(lm, balances, sequences, int(height), int(timestamp))
            return released

        def hooked_create(*args, **kwargs):
            if kwargs.get("wake_if_due") and not kwargs.get("allow_empty"):
                timestamp = int(createblock.time.time())
                head = node.db.get_canonical_head_block()
                height = int(head["header"]["block_number"]) + 1 if head else 0
                if node.has_due_terminal(node.chain_state._lifecycle_manager, height, timestamp):
                    kwargs["allow_empty"] = True
            return original_create(*args, **kwargs)

        consensus_engine.TauConsensusEngine.apply = hooked_apply
        consensus_engine._release_due_retractables = hooked_release
        createblock.create_block_from_mempool = hooked_create

    def evaluate(self, rule, event, inputs, tx_id, holding_id=None):
        outputs = self.workers[rule].evaluate(
            inputs, multi=True, record=False,
            source=f"b01-settlement-{event}-{tx_id}",
        )
        action = decode_action(outputs)
        self.events.append({
            "kind": "worker", "rule": rule, "event": event, "tx_id": tx_id,
            "holding_id": holding_id, "outputs": action["raw"],
        })
        return action

    def preflight(self, tx, timestamp, lm):
        operations = tx.get("operations", {})
        transfers = operations.get("1")
        if transfers:
            if len(transfers) != 1:
                raise PrototypeRefusal("prototype accepts one ordinary transfer leg")
            sender, recipient, amount_text = transfers[0]
            amount = int(amount_text)
            split = lm.prototype_rules.get(0)
            if recipient != split["owner"]:
                return None
            txid = tx_identifier(tx)
            inputs = base_inputs(timestamp, recipient, sender, recipient)
            inputs.update({2: str(amount), 200: "1", 201: str(amount)})
            for key, value in split["params"].items():
                inputs[key] = str(value)
            for key, value in split["parties"].items():
                inputs[key] = tau_address(value)
            parent = self.evaluate("split", "arrival", inputs, txid)
            if parent["total"] > amount or parent["terminal_at"] or parent["terminal_recipient"]:
                raise PrototypeRefusal("arrival spends too much or writes terminal fields")
            for leg in parent["legs"]:
                if leg["kind"] == 1 and leg["recipient"] == recipient:
                    raise PrototypeRefusal("arrival pay leg returns to receiving account")
            created = []
            for leg in parent["legs"]:
                if leg["kind"] != 2:
                    continue
                config = lm.prototype_rules.get(leg["slot"])
                if config is None or config["owner"] != recipient:
                    raise PrototypeRefusal("holding references an unknown account slot")
                hid = holding_identifier(txid, leg["index"])
                if hid in lm.prototype_holdings:
                    raise PrototypeRefusal("duplicate holding id")
                created_inputs = base_inputs(timestamp, recipient, sender, leg["recipient"])
                created_inputs.update({
                    2: str(leg["amount"]), 200: "4", 201: str(leg["amount"]),
                    207: str(timestamp),
                })
                for key, value in config["params"].items():
                    created_inputs[key] = str(value)
                for key, value in config["parties"].items():
                    created_inputs[key] = tau_address(value)
                initialized = self.evaluate("allowance", "created", created_inputs, txid, hid)
                if initialized["legs"] or initialized["wake"]:
                    raise PrototypeRefusal("created step writes legs or ordinary wake")
                if initialized["terminal_at"] <= timestamp or not initialized["terminal_recipient"]:
                    raise PrototypeRefusal("created step has invalid terminal fields")
                created.append({"leg": leg, "holding_id": hid, "config": copy.deepcopy(config),
                                "initialized": initialized, "payer": sender})
            return {"kind": "arrival", "tx_id": txid, "owner": recipient,
                    "gross": amount, "parent": parent, "created": created,
                    "timestamp": timestamp}

        if "250" not in operations:
            return None
        holding_id = format(output_number(operations["250"]), "064x") + format(0, "032x")
        wanted_prefix = format(output_number(operations["250"]), "064x")
        matches = [hid for hid in lm.prototype_holdings if hid.startswith(wanted_prefix)]
        if len(matches) != 1:
            raise PrototypeRefusal("request names no unique holding")
        holding_id = matches[0]
        holding = lm.prototype_holdings[holding_id]
        amount = int(operations["251"])
        recipient = address_from_output(operations["252"])
        sender = tx["sender_pubkey"]
        txid = tx_identifier(tx)
        config = holding["config"]
        inputs = base_inputs(timestamp, holding["owner"], holding["payer"], holding["beneficiary"])
        inputs.update({
            2: str(holding["principal"]), 200: "2", 201: str(amount),
            202: tau_address(sender), 203: tau_address(recipient),
            207: str(holding["created_at"]), 214: str(holding["registers"][0]),
            216: str(holding["registers"][1]), 232: str(holding["terminal_at"]),
            234: tau_address(holding["terminal_recipient"]), 236: str(holding["wake"]),
        })
        for key, value in config["params"].items():
            inputs[key] = str(value)
        for key, value in config["parties"].items():
            inputs[key] = tau_address(value)
        action = self.evaluate("allowance", "request", inputs, txid, holding_id)
        if action["total"] > holding["principal"] or action["terminal_at"] or action["terminal_recipient"]:
            raise PrototypeRefusal("request spends too much or rewrites terminal fields")
        if any(leg["kind"] != 1 for leg in action["legs"]):
            raise PrototypeRefusal("prototype request cannot create a holding")
        return {"kind": "request", "tx_id": txid, "holding_id": holding_id,
                "recipient": recipient, "action": action}

    @staticmethod
    def credit(balances, address, amount):
        balances[address] = int(balances.get(address, 0)) + int(amount)

    def commit_plan(self, plan, balances, lm):
        if plan["kind"] == "arrival":
            owner = plan["owner"]
            gross = plan["gross"]
            if int(balances.get(owner, 0)) < gross:
                raise RuntimeError("main's accepted arrival credit is missing")
            balances[owner] = int(balances[owner]) - gross
            for leg in plan["parent"]["legs"]:
                if leg["kind"] == 1:
                    self.credit(balances, leg["recipient"], leg["amount"])
            self.credit(balances, owner, gross - plan["parent"]["total"])
            for created in plan["created"]:
                leg = created["leg"]
                hid = created["holding_id"]
                initialized = created["initialized"]
                self.credit(balances, hid, leg["amount"])
                lm.prototype_holdings[hid] = {
                    "owner": plan["owner"], "payer": created["payer"],
                    "beneficiary": leg["recipient"], "slot": leg["slot"],
                    "principal": leg["amount"], "escrow_account": hid,
                    "created_at": plan["timestamp"],
                    "registers": [initialized["reg0"], initialized["reg1"]],
                    "wake": initialized["wake"], "terminal_at": initialized["terminal_at"],
                    "terminal_recipient": initialized["terminal_recipient"],
                    "config": created["config"],
                }
            return
        holding = lm.prototype_holdings[plan["holding_id"]]
        escrow = holding["escrow_account"]
        debit = plan["action"]["total"]
        if int(balances.get(escrow, 0)) != holding["principal"] or debit > holding["principal"]:
            raise RuntimeError("holding principal and escrow account disagree")
        balances[escrow] = int(balances[escrow]) - debit
        for leg in plan["action"]["legs"]:
            self.credit(balances, leg["recipient"], leg["amount"])
        holding["principal"] -= debit
        holding["registers"] = [plan["action"]["reg0"], plan["action"]["reg1"]]
        holding["wake"] = plan["action"]["wake"]

    @staticmethod
    def has_due_terminal(lm, height, timestamp):
        return any(int(row["terminal_at"]) <= timestamp for row in lm.prototype_holdings.values())

    def terminal_sweep(self, lm, balances, sequences, height, timestamp):
        due = sorted(
            ((row["terminal_at"], row["owner"], hid) for hid, row in lm.prototype_holdings.items()
             if int(row["terminal_at"]) <= timestamp),
        )
        for terminal_at, owner, hid in due:
            row = lm.prototype_holdings[hid]
            escrow = row["escrow_account"]
            principal = int(balances.pop(escrow, 0))
            if principal != int(row["principal"]):
                raise RuntimeError("terminal escrow principal mismatch")
            self.credit(balances, row["terminal_recipient"], principal)
            del lm.prototype_holdings[hid]
            self.events.append({
                "kind": "terminal", "holding_id": hid, "height": height,
                "timestamp": timestamp, "terminal_at": terminal_at,
                "recipient": row["terminal_recipient"], "amount": principal, "fee": 0,
            })

    def sign(self, payload, sender):
        from consensus.tx_signing import signing_message_bytes
        from py_ecc.bls import G2Basic as bls
        payload["signature"] = bls.Sign(
            self.keys[sender]["sk"], hashlib.sha256(signing_message_bytes(payload)).digest(),
        ).hex()
        return payload

    def send(self, sender, operations):
        from commands import sendtx
        payload = {
            "tx_type": "user_tx", "sender_pubkey": self.pk[sender],
            "sequence_number": int(self.chain_state.get_sequence_number(self.pk[sender])),
            "expiration_time": int(time.time()) + 3600, "expire_at_height": 5000,
            "fee_limit": "100000", "operations": operations,
        }
        result = sendtx.queue_transaction(json.dumps(self.sign(payload, sender)), propagate=False)
        if not result.get("ok"):
            raise RuntimeError("sendtx refused: " + json.dumps(result, default=str))
        return result

    def seal(self, timestamp, terminal=False):
        from commands import createblock
        real_time = createblock.time.time
        createblock.time.time = lambda: int(timestamp)
        try:
            result = createblock.create_block_from_mempool(wake_if_due=terminal)
        finally:
            createblock.time.time = real_time
        if "block_hash" not in result:
            raise RuntimeError("createblock failed: " + json.dumps(result, default=str))
        self.blocks.append(result)
        self.steps.append({"label": f"block_{result['header']['block_number']}",
                           "block_hash": result["block_hash"], "snapshot": self.snapshot()})
        return result

    def arrival(self, sender, amount, timestamp):
        submitted = self.send(sender, {"1": [[self.pk[sender], self.pk["alice"], str(amount)]]})
        sealed = self.seal(timestamp)
        return submitted, sealed

    def request(self, hid, amount, timestamp):
        operations = {
            "250": tau_number(int(hid[:64], 16), 256),
            "251": str(amount), "252": tau_address(self.pk["alice"]),
        }
        submitted = self.send("alice", operations)
        sealed = self.seal(timestamp)
        return submitted, sealed

    def snapshot(self):
        head = self.db.get_canonical_head_block()
        holdings = copy.deepcopy(self.chain_state._lifecycle_manager.prototype_holdings)
        return {
            "head_hash": head["block_hash"] if head else None,
            "head_number": int(head["header"]["block_number"]) if head else 0,
            "state_hash": head["header"]["state_hash"] if head else None,
            "balances": dict(sorted((str(k), int(v)) for k, v in self.chain_state._balances.items())),
            "sequences": dict(sorted((str(k), int(v)) for k, v in self.chain_state._sequence_numbers.items())),
            "holdings": {key: holdings[key] for key in sorted(holdings)},
        }

    def import_block(self, serialized):
        from block import Block
        parsed = json.loads(serialized)
        imported = Block.from_dict(parsed)
        if canonical_json(imported.to_dict()) != canonical_json(parsed):
            raise AssertionError("block JSON roundtrip changed canonical content")
        before = len(self.events)
        accepted = self.chain_state.process_new_block(imported)
        if accepted is not True:
            raise AssertionError("process_new_block refused " + imported.block_hash)
        self.steps.append({"block_hash": imported.block_hash,
                           "events": copy.deepcopy(self.events[before:]),
                           "snapshot": self.snapshot()})

    def result(self):
        return {
            "role": self.role, "scenario": self.scenario,
            "native_binding_version": importlib.metadata.version("tau-nanobind"),
            "windows_loopback_worker_transport": self.windows_transport,
            "worker_build_s": self.worker_build_s,
            "steps": self.steps, "events": self.events,
            "artifact_claims": self.artifact_claims,
            "final_snapshot": self.snapshot(), "blocks": self.blocks,
        }


def run_proposer(node):
    base = int(time.time()) - 31 * DAY
    if node.scenario in ("split", "refusal"):
        node.arrival("customer", 100, base)
    else:
        node.arrival("customer", 1000, base)
    if node.scenario == "composition":
        holdings = list(node.chain_state._lifecycle_manager.prototype_holdings)
        assert len(holdings) == 1
        for week in (1, 2, 3):
            node.request(holdings[0], 50, base + week * WEEK)
        before_workers = sum(event["kind"] == "worker" for event in node.events)
        node.seal(base + DURATION, terminal=True)
        after_workers = sum(event["kind"] == "worker" for event in node.events)
        assert before_workers == after_workers, "terminal sweep ran Tau"
    elif node.scenario == "two_payers":
        node.arrival("customer2", 1000, base + 1)
        before_workers = sum(event["kind"] == "worker" for event in node.events)
        node.seal(base + DURATION + 2, terminal=True)
        after_workers = sum(event["kind"] == "worker" for event in node.events)
        assert before_workers == after_workers, "two-payer terminal sweep ran Tau"
    return node.result()


def run_child(role, scenario, work, request=None, timeout=600):
    request_file = None
    args = [str(PYTHON), str(ROOT / "settlement_probe.py"),
            "--child", role, "--scenario", scenario, "--work", str(work)]
    if request is not None:
        request_file = work / f"{scenario}-{role}-request.json"
        request_file.write_text(canonical_json(request), encoding="utf-8")
        args.extend(["--request-file", str(request_file)])
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO) + os.pathsep + str(NATIVE_SITE) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    completed = subprocess.run(args, cwd=str(REPO), env=env, text=True, encoding="utf-8",
                               errors="replace", capture_output=True, timeout=timeout)
    result = None
    for line in completed.stdout.splitlines():
        if line.startswith(SENTINEL):
            result = json.loads(line[len(SENTINEL):])
    if completed.returncode != 0 or result is None:
        errors = [line for line in completed.stdout.splitlines() if line.startswith(ERROR_SENTINEL)]
        detail = errors[-1] if errors else canonical_json({
            "stdout_tail": completed.stdout[-6000:], "stderr_tail": completed.stderr[-6000:],
        })
        raise RuntimeError(f"{scenario}/{role} failed: {detail}")
    return result


def public_balance(snapshot, keys, name):
    return int(snapshot["balances"].get(keys[name]["pk"], 0))


def expected_snapshot_assertions(scenario, result):
    keys = actor_keys()
    pk = {name: row["pk"] for name, row in keys.items()}
    snap = result["final_snapshot"]
    bal = lambda name: int(snap["balances"].get(pk[name], 0))
    if scenario == "split":
        assert (bal("customer"), bal("a"), bal("b"), bal("c"), bal("miner")) == (99890, 20, 30, 50, 10)
        assert not snap["holdings"]
    elif scenario == "composition":
        assert (bal("customer"), bal("alice"), bal("miner")) == (98990, 970, 40), (bal("customer"), bal("alice"), bal("miner"), snap)
        assert not snap["holdings"]
        assert sum(event["kind"] == "terminal" for event in result["events"]) == 1
        assert result["events"][-1]["amount"] == 50
    elif scenario == "two_payers":
        assert (bal("customer"), bal("customer2"), bal("alice"), bal("miner")) == (99190, 99190, 1600, 20)
        returns = [event for event in result["events"] if event["kind"] == "terminal"]
        assert len(returns) == 2
        assert {event["recipient"] for event in returns} == {pk["customer"], pk["customer2"]}
        assert {event["amount"] for event in returns} == {200}
        assert not snap["holdings"]
    elif scenario in ("refusal", "created_refusal"):
        assert (bal("customer"), bal("alice"), bal("a"), bal("b"), bal("c"), bal("miner")) == (100000, 0, 0, 0, 0, 0)
        assert int(snap["sequences"].get(pk["customer"], 0)) == 0
        assert not snap["holdings"]
        assert len(result["blocks"]) == 1 and not result["blocks"][0]["tx_ids"]
        assert any(event["kind"] == "refusal" for event in result["events"])
    else:
        raise ValueError(scenario)


def comparable_snapshot(snapshot):
    return {key: snapshot[key] for key in ("head_hash", "head_number", "state_hash", "balances", "sequences", "holdings")}


def main_probe():
    started = time.perf_counter()
    results = {
        "status": "running",
        "scope": "Disclosed hook prototype, not production B01 integration, install, meter, RPC, state roots, or full B01.",
        "repo": str(REPO), "repo_commit": "920e551cef6c77c93dd8d82570259a3bf7df28bf",
        "script_sha256": hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest(),
        "proof_py_sha256": hashlib.sha256((B01 / "proof.py").read_bytes()).hexdigest(),
        "scenarios": {}, "limitations": [
            "One signed transaction per block; static out-of-band rule configuration.",
            "B01 worker preflight runs before main's ordinary signed transaction apply, not in final production order.",
            "Holding metadata rides on the lifecycle copy and principal uses a synthetic account; no B01 metadata root or durable sidecar schema.",
            "No admission preview, new signed RPC types, install screen, meter, current-o5 integration, payment records, queue limits, restart persistence, or reorg test.",
            "The independent follower covers split and composition process_new_block replay, not a fork switch.",
        ],
    }
    RESULTS.write_text(json.dumps(results, indent=2), encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="work-", dir=ROOT) as temporary:
        work = pathlib.Path(temporary)
        keys = actor_keys()
        genesis = work / "genesis.json"
        command = [
            str(PYTHON), "scripts/gen_genesis.py", "--validator-privkey",
            format(keys["miner"]["sk"], "064x"), "--genesis-balance", "0",
            "--base-fee", "10", "--network-id", "tau-b01-settlement",
            "--account", keys["customer"]["pk"] + ":100000",
            "--account", keys["customer2"]["pk"] + ":100000",
            "--account", keys["alice"]["pk"] + ":0", "--out", str(genesis),
        ]
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO) + os.pathsep + str(NATIVE_SITE)
        env["PYTHONIOENCODING"] = "utf-8"
        generated = subprocess.run(command, cwd=str(REPO), env=env, capture_output=True, text=True)
        if generated.returncode:
            raise RuntimeError("gen_genesis failed: " + generated.stdout + generated.stderr)
        for scenario in ("split", "composition", "two_payers", "refusal", "created_refusal"):
            proposer = run_child("proposer", scenario, work)
            expected_snapshot_assertions(scenario, proposer)
            row = {"proposer": proposer, "passed": True}
            if scenario in ("split", "composition"):
                follower = run_child("follower", scenario, work,
                                     {"blocks": [canonical_json(block) for block in proposer["blocks"]]},
                                     timeout=900)
                if comparable_snapshot(follower["final_snapshot"]) != comparable_snapshot(proposer["final_snapshot"]):
                    raise AssertionError(scenario + " follower canonical state mismatch")
                if follower["events"] != proposer["events"]:
                    raise AssertionError(scenario + " follower events differ")
                if any(claim["present"] for claim in follower["artifact_claims"]):
                    raise AssertionError("follower used a proposer commit artifact")
                row["follower"] = follower
            results["scenarios"][scenario] = row
            RESULTS.write_text(json.dumps(results, indent=2), encoding="utf-8")
    results["status"] = "passed"
    results["elapsed_s"] = time.perf_counter() - started
    RESULTS.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print("B01_SETTLEMENT_PASS " + canonical_json({
        "scenarios": list(results["scenarios"]), "elapsed_s": results["elapsed_s"],
        "results": str(RESULTS),
    }), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--child", choices=("proposer", "follower"))
    parser.add_argument("--scenario", choices=("split", "composition", "two_payers", "refusal", "created_refusal"))
    parser.add_argument("--work")
    parser.add_argument("--request-file")
    parser.add_argument("--worker-bootstrap", nargs=2)
    args = parser.parse_args()
    if args.worker_bootstrap:
        worker_bootstrap(args.worker_bootstrap[0], args.worker_bootstrap[1])
        return
    if args.child:
        try:
            work = pathlib.Path(args.work)
            node = Node(work, args.child, args.scenario, work / "genesis.json")
            if args.child == "proposer":
                result = run_proposer(node)
            else:
                request = json.loads(pathlib.Path(args.request_file).read_text(encoding="utf-8"))
                for serialized in request["blocks"]:
                    node.import_block(serialized)
                result = node.result()
            print(SENTINEL + canonical_json(result), flush=True)
            sys.stdout.flush()
            os._exit(0)
        except BaseException as exc:
            print(ERROR_SENTINEL + canonical_json({
                "type": type(exc).__name__, "error": str(exc), "traceback": traceback.format_exc(),
            }), flush=True)
            sys.stdout.flush()
            os._exit(1)
    main_probe()


if __name__ == "__main__":
    try:
        main()
    except BaseException as exc:
        failure = {"type": type(exc).__name__, "error": str(exc), "traceback": traceback.format_exc()}
        try:
            existing = json.loads(RESULTS.read_text(encoding="utf-8")) if RESULTS.exists() else {}
            existing["status"] = "failed"
            existing["failure"] = failure
            RESULTS.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
        finally:
            print("B01_SETTLEMENT_FAIL " + canonical_json(failure), flush=True)
        raise
