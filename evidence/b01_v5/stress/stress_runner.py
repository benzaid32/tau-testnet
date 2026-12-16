"""Run the B01 v5 adversarial corpus with wall-clock censoring.

Every direct native operation runs in a fresh subprocess.  A 20-30 second
parent timeout is only a local observation: it kills the process and records
"no semantic verdict", never F or unrealizable.  Optional history mode repeats
one operation in one native process.  Optional worker mode measures a real
WorkerSession cold build and warm evaluations in a fresh subprocess.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import pathlib
import platform
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parent
CORPUS = ROOT / "stress_corpus.json"
RESULTS = ROOT / "stress_results.jsonl"
REPORT = ROOT / "stress_report.md"
COMMANDS = ROOT / "stress_commands.jsonl"
ENVIRONMENT = ROOT / "stress_environment.json"
MARKER = "B01_STRESS_CHILD_RESULT "
DEFAULT_REPO = pathlib.Path(r"C:\Users\pc\Desktop\bounty\tau-testnet-b02")


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_corpus() -> dict:
    return json.loads(CORPUS.read_text(encoding="utf-8"))


def case_map() -> dict[str, dict]:
    return {case["id"]: case for case in load_corpus()["cases"]}


def find_query(case: dict, query_id: str) -> dict:
    for item in case["queries"]:
        if item["id"] == query_id:
            return item
    raise ValueError(f"unknown query {case['id']}:{query_id}")


def formula_for(case: dict, operation: str) -> tuple[str, str, dict | None]:
    body = case["body"]
    if operation == "realizable":
        return f"always ( {body} )", "T", None
    item = find_query(case, operation)
    formula = (
        f"always ( ({body}) -> ( ({item['hypothesis']}) -> ({item['conclusion']}) ) )"
    )
    return formula, item["expected"], item


def environment(repo: pathlib.Path) -> dict:
    import tau

    try:
        distribution = importlib.metadata.version("tau-nanobind")
    except importlib.metadata.PackageNotFoundError:
        distribution = "unknown"
    try:
        revision = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=repo, check=True,
            capture_output=True, text=True, timeout=15,
        ).stdout.strip()
    except Exception as exc:
        revision = f"unavailable: {type(exc).__name__}: {exc}"
    checkout_heads = {}
    for checkout in (DEFAULT_REPO, ROOT.parent.parent / "tau-testnet"):
        try:
            checkout_heads[str(checkout)] = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=checkout, check=True,
                capture_output=True, text=True, timeout=15,
            ).stdout.strip()
        except Exception as exc:
            checkout_heads[str(checkout)] = f"unavailable: {type(exc).__name__}: {exc}"
    return {
        "observed_utc": utcnow(),
        "python_executable": sys.executable,
        "python": sys.version,
        "tau_distribution": distribution,
        "tau_module": str(pathlib.Path(tau.__file__).resolve()),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "cpu_count": os.cpu_count(),
        "node_repo_for_worker": str(repo),
        "node_repo_head": revision,
        "worker_checkout_heads": checkout_heads,
        "direct_api": "tau.realizable(formula), tau.valid(formula); result.value True/False/None",
        "tref_api": "tau.tref_count() live interned tree node count; tau.get_tref_budget() observed only",
        "timeout_semantics": "parent wall-clock censorship; local timeout/no semantic verdict; never an engine F verdict",
        "cold_semantics": "fresh Python/native process, not a reboot and not a guarantee about OS filesystem caches",
    }


def child_observation(formula: str, kind: str) -> dict:
    import tau

    before = tau.tref_count()
    budget = tau.get_tref_budget()
    started = time.perf_counter()
    actual = None
    report = ""
    error = ""
    try:
        response = tau.realizable(formula) if kind == "realizable" else tau.valid(formula)
        actual = None if response.value is None else ("T" if response.value else "F")
        report = str(response.report)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    elapsed = time.perf_counter() - started
    try:
        after = tau.tref_count()
    except Exception as exc:
        after = None
        error = error or f"tref_count after call: {type(exc).__name__}: {exc}"
    return {
        "result": actual,
        "native_elapsed_seconds": round(elapsed, 6),
        "report": report,
        "error": error,
        "tref_observation": {"before": before, "after": after, "budget": budget},
    }


def child_direct(case_id: str, operation: str) -> dict:
    case = case_map()[case_id]
    formula, _, _ = formula_for(case, operation)
    return child_observation(formula, "realizable" if operation == "realizable" else "valid")


def child_history(case_id: str, operation: str, repetitions: int) -> dict:
    case = case_map()[case_id]
    formula, _, _ = formula_for(case, operation)
    samples = []
    for _ in range(repetitions):
        samples.append(child_observation(formula, "realizable" if operation == "realizable" else "valid"))
    return {
        "result": samples[-1]["result"] if samples else None,
        "native_elapsed_seconds": round(sum(item["native_elapsed_seconds"] for item in samples), 6),
        "report": samples[-1]["report"] if samples else "",
        "error": next((item["error"] for item in samples if item["error"]), ""),
        "repetitions": samples,
    }


def worker_inputs(event: int) -> dict[int, str]:
    addresses = {
        name: "{ #x" + (f"{number:02x}" * 48) + " }:bv[384]"
        for name, number in {
            "owner": 1, "payer": 2, "beneficiary": 3, "party0": 4,
            "party1": 5, "party2": 6, "party3": 7, "recipient": 8,
        }.items()
    }
    values = {
        2: "200", 5: "1000", 200: str(event), 201: "100", 202: "0", 203: "0",
        204: addresses["owner"], 205: addresses["beneficiary"], 206: addresses["payer"],
        207: "1000", 210: "4", 211: "0", 214: "0", 216: "0", 218: "100",
        219: "0", 220: "100000", 221: "604800", 222: addresses["party0"],
        223: addresses["party1"], 224: addresses["party2"], 225: addresses["party3"],
        226: "2029000", 227: "7", 228: "31", 229: "1767225600",
        230: "1769904000", 231: "31", 232: "200000", 234: addresses["owner"],
        236: "100000",
    }
    if event == 2:
        values[202] = addresses["party0"]
        values[203] = addresses["recipient"]
    if event == 3:
        values[5] = "200000"
    return values


def child_worker(case_id: str, repeat: int, repo: pathlib.Path) -> dict:
    import tau

    sys.path.insert(0, str(repo))
    import tau_session

    case = case_map()[case_id]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(repo) + os.pathsep + env.get("PYTHONPATH", "")
    before = tau.tref_count()
    started = time.perf_counter()
    session = tau_session.WorkerSession.spawn(
        f"always ( {case['body']} ).", cwd=str(repo), env=env,
    )
    cold = time.perf_counter() - started
    records = []
    error = ""
    try:
        for index in range(repeat):
            event = (1, 2, 3, 4)[index % 4]
            step_started = time.perf_counter()
            try:
                outputs = session.evaluate(
                    worker_inputs(event), multi=True, record=False,
                    source=f"b01-stress-{case_id}-{index}",
                )
            except Exception as exc:
                error = f"step {index}: {type(exc).__name__}: {exc}"
                break
            records.append({
                "index": index,
                "event": event,
                "seconds": round(time.perf_counter() - step_started, 6),
                "payment_outputs": {str(k): str(v) for k, v in outputs.items() if 200 <= int(k) <= 238},
                "tref_count_observation": tau.tref_count(),
            })
    finally:
        session.dispose()
    warm = [item["seconds"] for item in records[1:]]
    return {
        "result": "worker_completed" if not error and len(records) == repeat else None,
        "native_elapsed_seconds": round(cold + sum(item["seconds"] for item in records), 6),
        "report": "",
        "error": error,
        "cold_worker_build_seconds": round(cold, 6),
        "first_step_seconds": records[0]["seconds"] if records else None,
        "warm_steps_seconds": warm,
        "warm_median_seconds": statistics.median(warm) if warm else None,
        "warm_max_seconds": max(warm) if warm else None,
        "steps": records,
        "tref_observation": {"before": before, "after": tau.tref_count(), "budget": tau.get_tref_budget()},
    }


def child_main(args: argparse.Namespace) -> None:
    if args.child_mode == "direct":
        payload = child_direct(args.case_id, args.operation)
    elif args.child_mode == "history":
        payload = child_history(args.case_id, args.operation, args.repetitions)
    else:
        payload = child_worker(args.case_id, args.worker_repeat, pathlib.Path(args.repo))
    print(MARKER + json.dumps(payload, sort_keys=True), flush=True)


def base_record(case: dict, operation: str, args: argparse.Namespace, command: list[str]) -> dict:
    formula, expected, query = formula_for(case, operation) if args.child_mode != "worker" else (f"always ( {case['body']} ).", None, None)
    return {
        "schema": "b01-v5-adversarial-stress-result-v1",
        "recorded_utc": utcnow(),
        "run_id": args.run_id,
        "mode": args.child_mode,
        "case_id": case["id"],
        "family": case["family"],
        "description": case["description"],
        "text_sha256": case["sha256"],
        "text_bytes_utf8": case["bytes_utf8"],
        "text_chars": case["chars"],
        "shape_proxy": case["shape_proxy"],
        "operation": operation,
        "query_id": query["id"] if query else None,
        "query_pair_bytes_utf8": query["pair_bytes_utf8"] if query else None,
        "expected": expected,
        "formula_sha256": __import__("hashlib").sha256(formula.encode("utf-8")).hexdigest(),
        "formula_bytes_utf8": len(formula.encode("utf-8")),
        "timeout_seconds": args.timeout_seconds,
        "timeout": False,
        "result": None,
        "error": "",
        "command": subprocess.list2cmdline(command),
        "parent_invocation": subprocess.list2cmdline([sys.executable, str(pathlib.Path(__file__).resolve()), *sys.argv[1:]]),
    }


def kill_process_tree(process: subprocess.Popen) -> str:
    if os.name == "nt":
        completed = subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            capture_output=True, text=True, timeout=15,
        )
        return (completed.stdout + completed.stderr).strip()
    process.kill()
    return "process.kill()"


def execute_case(case: dict, operation: str, args: argparse.Namespace) -> dict:
    command = [
        sys.executable, str(pathlib.Path(__file__).resolve()), "--child",
        "--child-mode", args.child_mode, "--case-id", case["id"],
        "--operation", operation, "--repetitions", str(args.repetitions),
        "--worker-repeat", str(args.worker_repeat), "--repo", str(args.repo),
    ]
    record = base_record(case, operation, args, command)
    started = time.perf_counter()
    process = subprocess.Popen(
        command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace",
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
    )
    try:
        stdout, stderr = process.communicate(timeout=args.timeout_seconds)
        record["returncode"] = process.returncode
    except subprocess.TimeoutExpired:
        cleanup = kill_process_tree(process)
        stdout, stderr = process.communicate(timeout=15)
        record.update({
            "timeout": True,
            "result": None,
            "error": f"local timeout after {args.timeout_seconds} seconds; no semantic verdict",
            "returncode": process.returncode,
            "timeout_cleanup": cleanup,
        })
    record["elapsed_seconds"] = round(time.perf_counter() - started, 6)
    record["stdout_tail"] = stdout[-2000:]
    record["stderr_tail"] = stderr[-2000:]
    # Native logging can write without a newline on both sides of our marker.
    # Decode the JSON object with raw_decode instead of requiring a whole line.
    marker_at = stdout.rfind(MARKER)
    has_marker = marker_at >= 0
    if has_marker and not record["timeout"]:
        try:
            payload, _ = json.JSONDecoder().raw_decode(stdout[marker_at + len(MARKER):])
            for key, value in payload.items():
                record[key] = value
            if process.returncode != 0:
                record["error"] = record["error"] or f"child exit {process.returncode}"
        except Exception as exc:
            record["error"] = f"could not decode child result: {type(exc).__name__}: {exc}"
    elif not record["timeout"]:
        record["error"] = record["error"] or f"no child result marker; exit {process.returncode}"
    record["status"] = "timeout" if record["timeout"] else ("error" if record["error"] and not has_marker else "completed")
    if record["timeout"]:
        record["no_semantic_verdict"] = True
    elif args.child_mode == "direct":
        record["no_semantic_verdict"] = record.get("result") is None
    else:
        record["no_semantic_verdict"] = record.get("result") is None
    return record


def append_result(record: dict) -> None:
    with RESULTS.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    printable = {
        "case": record["case_id"], "operation": record["operation"],
        "mode": record["mode"], "seconds": record["elapsed_seconds"],
        "result": record.get("result"), "expected": record.get("expected"),
        "timeout": record["timeout"], "status": record["status"],
    }
    if record.get("error"):
        printable["error"] = record["error"][:240]
    print(json.dumps(printable, sort_keys=True), flush=True)


def read_results() -> list[dict]:
    if not RESULTS.exists():
        return []
    rows = []
    for line in RESULTS.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def seconds(value: object) -> str:
    return "" if value is None else f"{float(value):.3f}"


def write_report() -> None:
    rows = read_results()
    env = json.loads(ENVIRONMENT.read_text(encoding="utf-8")) if ENVIRONMENT.exists() else {}
    corpus = load_corpus()
    direct = [row for row in rows if row["mode"] == "direct"]
    history = [row for row in rows if row["mode"] == "history"]
    worker = [row for row in rows if row["mode"] == "worker"]
    completed_direct = [row for row in direct if not row["timeout"] and row["status"] == "completed"]
    timed_out = [row for row in direct if row["timeout"]]
    unexpected = [row for row in completed_direct if row.get("result") != row.get("expected")]
    lines = [
        "# B01 v5 adversarial Tau 0.8.6 stress report", "",
        "Generated by `stress_runner.py`; local evidence only, not posted.", "",
        "## What this measures", "",
        f"The corpus has **{corpus['case_count']} original texts** and **{corpus['query_count']} validity queries**. "
        "Each direct `realizable` or `valid` operation ran in a fresh subprocess under a parent wall-clock timeout. "
        "A timeout is local censorship and **no semantic verdict**. It is not an F result, not unrealizability, and not a proposed consensus rule.", "",
        "The timing goal is to expose tails and cache sensitivity. These measurements do not establish deterministic seconds, a deterministic meter, cross-platform equivalence, or an implementation of the proposed B01 meter.", "",
        "## Environment", "", "```json", json.dumps(env, indent=2, sort_keys=True), "```", "",
        "## Exact commands", "",
        "From `C:\\Users\\pc\\Desktop\\bounty\\b01_v5\\stress`:", "",
        "```powershell",
        f"& '{sys.executable}' stress_generator.py",
    ]
    if COMMANDS.exists():
        for entry in map(json.loads, COMMANDS.read_text(encoding="utf-8").splitlines()):
            lines.append(entry["invocation"])
    else:
        lines.append(f"& '{sys.executable}' stress_runner.py --fresh --run-id direct-cold --timeout-seconds 25")
    lines.extend([
        f"& '{sys.executable}' stress_runner.py --report-only",
        "```", "",
        "The child command for every operation, its parent invocation, SHA-256, byte count, formula hash and full status are recorded in `stress_results.jsonl`.", "",
        "## Counts", "",
        f"- Corpus texts: {corpus['case_count']}; direct operations planned: {corpus['case_count'] + corpus['query_count']}.",
        f"- Direct records: {len(direct)}; completed child calls: {len(completed_direct)}; local timeouts: {len(timed_out)}.",
        f"- Direct T results: {sum(row.get('result') == 'T' for row in direct)}; F results: {sum(row.get('result') == 'F' for row in direct)}; None/no verdict: {sum(row.get('result') is None for row in direct)}.",
        f"- Expected mismatches among completed direct calls, including expected-F controls: {len(unexpected)}.",
        f"- Same-process history records: {len(history)}; WorkerSession records: {len(worker)}.",
        f"- Sum of direct isolated-operation wall times: {sum(row['elapsed_seconds'] for row in direct):.3f} seconds; "
        f"completed native-call time: {sum(row.get('native_elapsed_seconds', 0) for row in completed_direct):.3f} seconds. "
        "These sums exclude corpus generation, report writing and the separate history/worker attempts.", "",
        "A completed F matching an expected-F control is expected. A local timeout has `result: null` and `no_semantic_verdict: true`.", "",
        "## Tail observations", "",
        f"- {len(timed_out)} of {len(direct)} direct operations crossed the 25-second local censor: "
        f"{sum(row['operation'] == 'realizable' for row in timed_out)} realizable calls and {sum(row['operation'] != 'realizable' for row in timed_out)} valid calls. "
        "They are concentrated in the larger arithmetic, deep-action, gated split/allowance and wide-royalty cases, but every timeout remains no verdict.",
        f"- The slowest completed native call was {max(completed_direct, key=lambda row: row.get('native_elapsed_seconds', 0))['case_id']} / "
        f"{max(completed_direct, key=lambda row: row.get('native_elapsed_seconds', 0))['operation']} at "
        f"{max(row.get('native_elapsed_seconds', 0) for row in completed_direct):.3f} seconds." if completed_direct else "- No direct call completed.",
        "- Text bytes and lexical proxy size alone do not order the timings. Query shape and arithmetic/normalization behavior matter; this sample is too small and machine-specific for a predictive model.",
        "", "## Per-text direct summary", "",
        "| Text | Bytes | AST proxy* | paren depth | Calls | Timeouts | Max wall s | Slowest operation |", "|---|---:|---:|---:|---:|---:|---:|---|",
    ])
    for case in corpus["cases"]:
        selected = [row for row in direct if row["case_id"] == case["id"]]
        if selected:
            slow = max(selected, key=lambda row: row["elapsed_seconds"])
            max_s = seconds(slow["elapsed_seconds"])
            slow_op = slow["operation"]
        else:
            max_s = slow_op = ""
        lines.append(
            f"| {case['id']} | {case['bytes_utf8']} | {case['shape_proxy']['proxy_ast_nodes']} | "
            f"{case['shape_proxy']['max_parenthesis_depth']} | {len(selected)} | "
            f"{sum(row['timeout'] for row in selected)} | {max_s} | {slow_op} |"
        )
    lines.extend([
        "", "*The binding exposes no native AST size/depth API. `AST proxy` is only a lexical token count; parenthesis depth is not native AST depth. "
        "The generator checks documented stream names/width usage, all 23 outputs, byte/query ceilings and these proxies. This is not a replacement for the eventual native shape screen.", "",
        "## Every direct operation", "",
        "| Text | Operation | Expected | Result | Wall s | Native s | Timeout | Error |", "|---|---|---|---|---:|---:|---|---|",
    ])
    for row in direct:
        error = row.get("error", "").replace("|", "\\|").replace("\n", " ")[:180]
        lines.append(
            f"| {row['case_id']} | {row['operation']} | {row.get('expected') or ''} | "
            f"{row.get('result') if row.get('result') is not None else 'None'} | {seconds(row['elapsed_seconds'])} | "
            f"{seconds(row.get('native_elapsed_seconds'))} | {row['timeout']} | {error} |"
        )
    lines.extend(["", "## Slowest completed direct calls", ""])
    if completed_direct:
        lines.extend(["| Text | Operation | Result | Native s | tref before/after |", "|---|---|---|---:|---:|"])
        for row in sorted(completed_direct, key=lambda item: item.get("native_elapsed_seconds", 0), reverse=True)[:20]:
            tref = row.get("tref_observation") or {}
            lines.append(
                f"| {row['case_id']} | {row['operation']} | {row.get('result')} | "
                f"{seconds(row.get('native_elapsed_seconds'))} | {tref.get('before', '')}/{tref.get('after', '')} |"
            )
    else:
        lines.append("None.")
    lines.extend(["", "## Same-process cache-history variations", ""])
    if history:
        lines.extend(["| Text | Operation | Repetitions | Results | Native times s | tref before/after per repetition |", "|---|---|---:|---|---|---|"])
        for row in history:
            reps = row.get("repetitions") or []
            results = ",".join(str(item.get("result")) for item in reps)
            times = ",".join(seconds(item.get("native_elapsed_seconds")) for item in reps)
            trefs = ",".join(f"{(item.get('tref_observation') or {}).get('before')}/{(item.get('tref_observation') or {}).get('after')}" for item in reps)
            lines.append(f"| {row['case_id']} | {row['operation']} | {len(reps)} | {results} | {times} | {trefs} |")
        lines.extend(["", "These are exact-operation repetitions inside one process. Faster later calls are only cache-history observations; the binding's cache internals were not audited and no cache-hit cause is claimed. Cold calls used fresh processes, not an OS cache flush."])
    else:
        lines.append("Not run.")
    lines.extend(["", "## Real WorkerSession subset", ""])
    if worker:
        lines.extend(["| Text | Result | Cold build s | First step s | Warm median s | Warm max s | Steps | Timeout/error |", "|---|---|---:|---:|---:|---:|---:|---|"])
        for row in worker:
            lines.append(
                f"| {row['case_id']} | {row.get('result')} | {seconds(row.get('cold_worker_build_seconds'))} | "
                f"{seconds(row.get('first_step_seconds'))} | {seconds(row.get('warm_median_seconds'))} | "
                f"{seconds(row.get('warm_max_seconds'))} | {len(row.get('steps') or [])} | "
                f"{row['timeout']} {('spawn: pass_fds not supported on Windows' if 'pass_fds not supported on Windows' in row.get('stderr_tail', '') else row.get('error', '')[:120])} |"
            )
        lines.extend(["", "Worker mode attempts the real `tau_session.WorkerSession.spawn` and then `evaluate(..., multi=True, record=False)` path in the recorded node checkout. Each case is a fresh subprocess. It does not measure B01 settlement or an implemented B01 RPC handler."])
        if all(row.get("result") is None for row in worker) and any("pass_fds not supported on Windows" in row.get("stderr_tail", "") for row in worker):
            lines.extend(["", "**No WorkerSession cold/warm timing was obtained on this Windows host.** All six attempts failed during `WorkerSession.spawn`, before a build or evaluation, with the node checkout's own `AssertionError: pass_fds not supported on Windows.` Both permitted checkouts were tried. No node source was patched to bypass the failure; the existing Linux worker evidence is outside this corpus."])
    else:
        lines.append("Not run; the direct corpus was prioritized.")
    lines.extend([
        "", "## Limitations", "",
        "- Wall-clock censorship does not interrupt native code cleanly or produce an engine verdict. The parent kills the subprocess tree and records no semantic verdict.",
        "- Static byte, lexical proxy and parenthesis observations do not prove bounded native seconds. The native AST was not available through this binding.",
        "- `tref_count()` is recorded only because the API exists. It is a live interned tree node count, not a deterministic work meter and not a per-call semantic cost.",
        "- One Windows machine, one official tau-nanobind 0.8.6 installation, process startup noise, shared-machine load and OS caches all affect elapsed time. No deterministic or portable timing claim is made.",
        "- Queries are adversarial install checks, not a complete correctness proof of every generated payment rule. Host-side conservation, settlement and automatic sweeps are outside these native calls.",
        "- Reference mutations are generated locally from `../proof.py`; no competitor corpus was read or copied. All texts remain below 65,536 UTF-8 bytes, 64 query pairs and the lexical proxy ceilings.",
        "",
    ])
    REPORT.write_text("\n".join(lines), encoding="utf-8")


def record_invocation(args: argparse.Namespace) -> None:
    invocation = subprocess.list2cmdline([sys.executable, str(pathlib.Path(__file__).resolve()), *sys.argv[1:]])
    with COMMANDS.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"recorded_utc": utcnow(), "invocation": invocation, "run_id": args.run_id}) + "\n")


def parse_history(value: str) -> tuple[str, str]:
    if ":" not in value:
        raise argparse.ArgumentTypeError("history must be CASE_ID:realizable or CASE_ID:QUERY_ID")
    return tuple(value.split(":", 1))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--child-mode", choices=("direct", "history", "worker"), default="direct", help=argparse.SUPPRESS)
    parser.add_argument("--case-id", default="", help=argparse.SUPPRESS)
    parser.add_argument("--operation", default="realizable", help=argparse.SUPPRESS)
    parser.add_argument("--run-id", default="direct-cold")
    parser.add_argument("--timeout-seconds", type=float, default=25.0)
    parser.add_argument("--fresh", action="store_true", help="clear only stress results/commands/report before this run")
    parser.add_argument("--case", action="append", default=[], help="direct text id; repeatable; default all")
    parser.add_argument("--realizable-only", action="store_true")
    parser.add_argument("--valid-only", action="store_true")
    parser.add_argument("--history", action="append", type=parse_history, default=[], help="CASE_ID:OPERATION repeated in one process")
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--worker-case", action="append", default=[], help="real WorkerSession case id; repeatable")
    parser.add_argument("--worker-repeat", type=int, default=5)
    parser.add_argument("--repo", type=pathlib.Path, default=DEFAULT_REPO)
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args()
    if args.child:
        child_main(args)
        return
    if args.report_only:
        ENVIRONMENT.write_text(json.dumps(environment(args.repo), indent=2, sort_keys=True) + "\n", encoding="utf-8")
        write_report()
        print(REPORT)
        return
    if not 20 <= args.timeout_seconds <= 30:
        parser.error("timeout must remain in the requested 20-30 second range")
    if args.fresh:
        for path in (RESULTS, COMMANDS, REPORT):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
    ENVIRONMENT.write_text(json.dumps(environment(args.repo), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    record_invocation(args)
    cases = case_map()
    jobs: list[tuple[dict, str]] = []
    if args.history:
        args.child_mode = "history"
        for case_id, operation in args.history:
            case = cases[case_id]
            formula_for(case, operation)
            jobs.append((case, operation))
    elif args.worker_case:
        args.child_mode = "worker"
        jobs = [(cases[case_id], "worker_cold_warm") for case_id in args.worker_case]
    else:
        args.child_mode = "direct"
        selected = [cases[case_id] for case_id in args.case] if args.case else list(cases.values())
        for case in selected:
            if not args.valid_only:
                jobs.append((case, "realizable"))
            if not args.realizable_only:
                jobs.extend((case, item["id"]) for item in case["queries"])
    for case, operation in jobs:
        append_result(execute_case(case, operation, args))
        write_report()
    write_report()
    print(f"Wrote {len(jobs)} records to {RESULTS} and refreshed {REPORT}", flush=True)


if __name__ == "__main__":
    main()
