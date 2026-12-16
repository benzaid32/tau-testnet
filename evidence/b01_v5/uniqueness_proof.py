"""Native install-time output-uniqueness proof and ambiguous-rule control."""

import hashlib
import importlib.metadata
import json
import platform
import re
import time
from pathlib import Path

import tau

from proof import RULES, Z24, no_legs, out


ROOT = Path(__file__).resolve().parent


def duplicate_outputs(body):
    matches = re.findall(r"\bo(\d+)\[t\]:bv\[(\d+)\]", body)
    widths = {int(number): int(width) for number, width in matches}
    if len(widths) != 23:
        raise ValueError(f"expected 23 output streams, got {len(widths)}")

    def rename(match):
        return f"o{1000 + int(match.group(1))}[t]"

    duplicate = re.sub(r"\bo(\d+)\[t\]", rename, body)
    equalities = " && ".join(
        f"(o{number}[t]:bv[{widths[number]}] = o{1000 + number}[t]:bv[{widths[number]}])"
        for number in sorted(widths)
    )
    return duplicate, equalities


def uniqueness_formula(body):
    duplicate, equalities = duplicate_outputs(body)
    return f"always ( ({body}) && ({duplicate}) -> ({equalities}) )"


def run(kind, name, formula, expected):
    started = time.perf_counter()
    error = ""
    try:
        answer = tau.realizable(formula) if kind == "realizable" else tau.valid(formula)
        actual = None if answer.value is None else ("T" if answer.value else "F")
        report = str(answer.report)
    except Exception as exc:
        actual = None
        report = ""
        error = f"{type(exc).__name__}: {exc}"
    row = {
        "kind": kind,
        "name": name,
        "expected": expected,
        "actual": actual,
        "seconds": round(time.perf_counter() - started, 6),
        "formula": formula,
        "error": error,
        "report": report,
    }
    print(name, "expected", expected, "got", actual, "seconds", row["seconds"], flush=True)
    return row


def main():
    split = RULES["split"]()
    ambiguous = no_legs().replace(
        f"({out(0, 0, 24)} = {Z24})",
        f"(({out(0, 0, 24)} = {Z24}) || ({out(0, 0, 24)} = {{ 1 }}:bv[24]))",
        1,
    )
    assert ambiguous != no_legs()
    rows = [
        run("valid", "split has one unique 23-output packet", uniqueness_formula(split), "T"),
        run("realizable", "ambiguous output control is realizable", f"always ( {ambiguous} )", "T"),
        run("valid", "ambiguous output control fails uniqueness", uniqueness_formula(ambiguous), "F"),
    ]
    report = {
        "tau_nanobind": importlib.metadata.version("tau-nanobind"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "proof_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "split_text_sha256": hashlib.sha256(split.encode()).hexdigest(),
        "checks": len(rows),
        "unexpected_count": sum(row["actual"] != row["expected"] for row in rows),
        "total_seconds": round(sum(row["seconds"] for row in rows), 6),
        "results": rows,
        "scope": "Direct native proof of the install uniqueness construction and an expected-F ambiguous control; no host settlement or meter claim.",
    }
    (ROOT / "uniqueness_results.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "results"}, indent=2))
    raise SystemExit(0 if report["unexpected_count"] == 0 else 1)


if __name__ == "__main__":
    main()
