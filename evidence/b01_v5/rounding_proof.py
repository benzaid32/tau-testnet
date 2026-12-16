"""Supplemental native Tau 0.8.6 royalty rounding evidence.

Run with .venv\Scripts\python.exe.  This does not modify proof.py artifacts.
"""

import hashlib
import importlib.metadata
import json
import platform
import time
from pathlib import Path

import tau

from proof import ARRIVAL, I201, I210, RULES, all_unused, bv, out, royalty_share


ROOT = Path(__file__).resolve().parent
RESULT_PATH = ROOT / "rounding_results.json"


def run(name, hypothesis, conclusion, expected="T"):
    formula = f"always ( ({RULES['royalty']()}) -> ( ({hypothesis}) -> ({conclusion}) ) )"
    started = time.perf_counter()
    error = ""
    try:
        answer = tau.valid(formula)
        actual = None if answer.value is None else ("T" if answer.value else "F")
        report = str(answer.report)
    except Exception as exc:
        actual = None
        report = ""
        error = f"{type(exc).__name__}: {exc}"
    row = {
        "name": name,
        "expected": expected,
        "actual": actual,
        "seconds": round(time.perf_counter() - started, 6),
        "hypothesis": hypothesis,
        "conclusion": conclusion,
        "formula": formula,
        "error": error,
        "report": report,
    }
    print(name, "expected", expected, "got", actual, "seconds", row["seconds"], flush=True)
    return row


def main():
    share = royalty_share()
    product = f"((bv[38]) {I201} * (bv[38]) {I210})"
    out38 = f"(bv[38]) {out(0, 0, 24)}"
    configured = f"({I210} <= {bv(9999, 16)})"
    floor = (
        f"(({out38} * {bv(10000, 38)}) <= {product}) && "
        f"({product} < (({out38} + {bv(1, 38)}) * {bv(10000, 38)})) && "
        f"({out(0, 0, 24)} <= {I201})"
    )
    rows = [
        run("royalty universal floor quotient bounds", f"{ARRIVAL} && {configured}", floor),
        run(
            "royalty maximum gross and 9999bp exact",
            f"{ARRIVAL} && ({I201} = {bv(16777215, 24)}) && ({I210} = {bv(9999, 16)})",
            f"({out(0, 0, 24)} = {bv(16775537, 24)}) && (({I201} - {out(0, 0, 24)}) = {bv(1678, 24)})",
        ),
        run(
            "royalty one unit gross has zero share and no leg",
            f"{ARRIVAL} && ({I201} = {bv(1, 24)}) && ({I210} = {bv(9999, 16)})",
            all_unused(),
        ),
        run(
            "royalty floor off-by-one control",
            f"{ARRIVAL} && ({I201} = {bv(101, 24)}) && ({I210} = {bv(2000, 16)})",
            f"({out(0, 0, 24)} = {bv(21, 24)})",
            "F",
        ),
    ]
    report = {
        "tau_nanobind": importlib.metadata.version("tau-nanobind"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "proof_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "checks": len(rows),
        "unexpected_count": sum(row["actual"] != row["expected"] for row in rows),
        "total_seconds": round(sum(row["seconds"] for row in rows), 6),
        "results": rows,
        "scope": "Direct native Tau validity checks only; no host settlement or meter claim.",
    }
    RESULT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "results"}, indent=2))
    raise SystemExit(0 if report["unexpected_count"] == 0 else 1)


if __name__ == "__main__":
    main()
