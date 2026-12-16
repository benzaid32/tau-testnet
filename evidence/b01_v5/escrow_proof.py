"""Original B01 v5 two-of-three work-escrow text and native Tau checks."""

import hashlib
import importlib.metadata
import json
import platform
import time
from pathlib import Path

import tau

from proof import (
    ARRIVAL, CREATED, DUE, I2, I200, I201, I202, I203, I204, I205, I206,
    I207, I210, I214, I216, I218, I219, I220, I221, I222, I223, I224,
    I225, I236, O232, O236, O238, REQUEST, RULES, TRUE, Z8, Z16, Z24, Z64, action,
    all_unused, branch, bv, canonical_legs, no_legs, out, total_amount,
)


ROOT = Path(__file__).resolve().parent
O8 = bv(1, 8)


def escrow_body():
    worker = I218
    defect = f"(bv[24]) {I219}"
    warranty = f"(bv[24]) {I220}"
    worker26 = f"(bv[26]) {worker}"
    defect26 = f"(bv[26]) ({defect})"
    warranty26 = f"(bv[26]) ({warranty})"
    total26 = f"({worker26} + {defect26} + {warranty26})"
    remainder = f"(bv[24]) ((bv[26]) {I2} - {total26})"
    valid_total = (
        f"({worker} > {Z24}) && ({defect} > {Z24}) && ({warranty} > {Z24}) && "
        f"({I219} <= {bv(16777215, 64)}) && ({I220} <= {bv(16777215, 64)}) && "
        f"({I210} >= {bv(1, 16)}) && ({I210} <= {bv(15, 16)}) && "
        f"({total26} < (bv[26]) {I2})"
    )
    created = no_legs(
        Z24, Z64, Z64,
        terminal_at=f"({I207} + {I221})", terminal_recipient=I206,
    )
    default = no_legs(I214, I216, I236)
    result = default
    reviewers_distinct = f"({I222} != {I223}) && ({I222} != {I224}) && ({I223} != {I224})"
    # Each reviewer gets one bit.  A repeated bit records nothing.  The first
    # distinct bit is stored.  The second distinct bit settles if fully funded.
    for bit, party in ((1, I222), (2, I223), (4, I224)):
        masks_with_bit = {
            1: (1, 3, 5, 7),
            2: (2, 3, 6, 7),
            4: (4, 5, 6, 7),
        }[bit]
        already = " || ".join(f"({I214} = {bv(mask, 24)})" for mask in masks_with_bit)
        new_mask = f"({I214} + {bv(bit, 24)})"
        first = f"({I214} = {Z24})"
        second = f"!({already}) && !{first}"
        payout = action(
            new_mask, bv(1, 64), Z64, close=O8,
            legs=[
                (0, worker, I225),
                (1, defect, I203),
                (2, warranty, I205, bv(2, 8), I210),
                (3, remainder, I204),
            ],
        )
        settle = branch(valid_total, payout, default)
        record_first = no_legs(new_mask, I216, I236)
        reviewer = branch(
            f"({I216} = {Z64})",
            branch(already, default, branch(first, record_first, settle)),
            default,
        )
        result = branch(
            f"{REQUEST} && ({I202} = {party}) && {reviewers_distinct}", reviewer, result
        )
    return branch(CREATED, created, result)


def run(kind, name, hypothesis, conclusion, expected="T"):
    body = escrow_body()
    formula = f"always ( {body} )" if kind == "realizable" else f"always ( ({body}) -> ( ({hypothesis}) -> ({conclusion}) ) )"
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
        "kind": kind, "name": name, "expected": expected, "actual": actual,
        "seconds": round(time.perf_counter() - started, 6),
        "hypothesis": hypothesis, "conclusion": conclusion,
        "formula": formula, "error": error, "report": report,
    }
    print(name, "expected", expected, "got", actual, "seconds", row["seconds"], flush=True)
    return row


def main():
    text = escrow_body()
    worker = I218
    defect = f"(bv[24]) {I219}"
    warranty = f"(bv[24]) {I220}"
    total26 = f"((bv[26]) {worker} + (bv[26]) ({defect}) + (bv[26]) ({warranty}))"
    remainder = f"(bv[24]) ((bv[26]) {I2} - {total26})"
    reviewers_distinct = f"({I222} != {I223}) && ({I222} != {I224}) && ({I223} != {I224})"
    request0 = f"{REQUEST} && ({I202} = {I222}) && ({I216} = {Z64})"
    request1_base = f"{REQUEST} && ({I202} = {I223})"
    request1 = f"{request1_base} && ({I216} = {Z64})"
    configured = (
        f"({I218} = {bv(500, 24)}) && ({I219} = {bv(100, 64)}) && "
        f"({I220} = {bv(200, 64)}) && ({I210} = {bv(4, 16)}) && ({I2} = {bv(1000, 24)}) && "
        f"{reviewers_distinct}"
    )
    expected_payout = action(
        bv(3, 24), bv(1, 64), Z64, close=O8,
        legs=[
            (0, worker, I225), (1, defect, I203),
            (2, warranty, I205, bv(2, 8), I210), (3, remainder, I204),
        ],
    )
    rows = [
        run("realizable", "escrow realizable", "", ""),
        run("valid", "escrow canonical legs", TRUE, canonical_legs()),
        run("valid", "escrow created sets terminal and no legs", CREATED,
            f"{all_unused()} && ({O232} = {Z8}) && ({O236} = ({I207} + {I221})) && ({O238} = {I206})"),
        run("valid", "escrow first reviewer records one bit",
            f"{request0} && ({I214} = {Z24}) && {reviewers_distinct}",
            no_legs(bv(1, 24), Z64, I236)),
        run("valid", "escrow aliased reviewers cannot approve",
            f"{REQUEST} && ({I202} = {I222}) && ({I222} = {I223}) && ({I214} = {Z24}) && ({I216} = {Z64})",
            no_legs(Z24, Z64, I236)),
        run("valid", "escrow duplicate reviewer cannot settle", f"{request0} && ({I214} = {bv(1, 24)})",
            no_legs(bv(1, 24), Z64, I236)),
        run("valid", "escrow second distinct reviewer pays four atomic legs",
            f"{request1} && ({I214} = {bv(1, 24)}) && {configured}", expected_payout),
        run("valid", "escrow short balance records no second approval or payment",
            f"{request1} && ({I214} = {bv(1, 24)}) && ({I218} = {bv(500, 24)}) && ({I219} = {bv(100, 64)}) && ({I220} = {bv(200, 64)}) && ({I210} = {bv(4, 16)}) && ({I2} = {bv(800, 24)})",
            no_legs(bv(1, 24), Z64, I236)),
        run("valid", "escrow wrong signer preserves state",
            f"{REQUEST} && ({I202} != {I222}) && ({I202} != {I223}) && ({I202} != {I224})",
            no_legs(I214, I216, I236)),
        run("valid", "escrow paid marker blocks another settlement",
            f"{request1_base} && ({I214} = {bv(1, 24)}) && ({I216} = {bv(1, 64)}) && {configured}",
            no_legs(bv(1, 24), bv(1, 64), I236)),
        run("valid", "escrow payout never exceeds source", TRUE, f"({total_amount()}) <= (bv[26]) {I2}"),
        run("valid", "escrow wrong worker amount control",
            f"{request1} && ({I214} = {bv(1, 24)}) && {configured}",
            f"({out(0, 0, 24)} != {bv(500, 24)})", "F"),
    ]
    unexpected = sum(row["actual"] != row["expected"] for row in rows)
    report = {
        "tau_nanobind": importlib.metadata.version("tau-nanobind"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "proof_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "text_length": len(text),
        "checks": len(rows),
        "unexpected_count": unexpected,
        "total_seconds": round(sum(row["seconds"] for row in rows), 6),
        "results": rows,
        "scope": "Direct native Tau checks for an original two-of-three work-escrow text; no host settlement or meter claim.",
    }
    (ROOT / "escrow_results.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (ROOT / "escrow_text.md").write_text("# B01 v5 work escrow exact text\n\n```tau\nalways ( " + text + " ).\n```\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "results"}, indent=2))
    raise SystemExit(0 if unexpected == 0 else 1)


if __name__ == "__main__":
    main()
