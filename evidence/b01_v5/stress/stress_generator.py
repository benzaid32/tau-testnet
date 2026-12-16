"""Generate an original adversarial corpus for the B01 v5 payment-rule ABI.

This writes stress_corpus.json beside this script.  It reads ../proof.py only to
reuse its ABI constructors and to make explicit local mutations of its four
reference bodies.  No competitor text is read or embedded.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import pathlib
import re
import sys
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parent
PROOF = ROOT.parent / "proof.py"
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("b01_v5_stress_proof_abi", PROOF)
P = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(P)

bv, iv, ov = P.bv, P.iv, P.ov
Z8, O8, Z16, Z24, Z64 = P.Z8, P.O8, P.Z16, P.Z24, P.Z64
I2, I5, I201, I202, I203 = P.I2, P.I5, P.I201, P.I202, P.I203
I207, I210, I211 = P.I207, P.I210, P.I211
I214, I216, I218, I219 = P.I214, P.I216, P.I218, P.I219
I220, I222, I223, I224, I225 = P.I220, P.I222, P.I223, P.I224, P.I225
I226, I227, I228, I229, I230 = P.I226, P.I227, P.I228, P.I229, P.I230
I231, I232, I236 = P.I231, P.I232, P.I236
O226, O228, O232, O234, O236, O238 = P.O226, P.O228, P.O232, P.O234, P.O236, P.O238
ARRIVAL, REQUEST, DUE, CREATED, TRUE = P.ARRIVAL, P.REQUEST, P.DUE, P.CREATED, P.TRUE
action, branch, no_legs = P.action, P.branch, P.no_legs
out = P.out

ALLOWED_INPUTS = {
    2, 5, 200, 201, 202, 203, 204, 205, 206, 207, 210, 211, 214, 216,
    218, 219, 220, 221, 222, 223, 224, 225, 226, 227, 228, 229, 230,
    231, 232, 234, 236,
}
EXPECTED_OUTPUTS = {
    *(200 + 4 * k + offset for k in range(4) for offset in range(4)),
    224, 226, 228, 232, 234, 236, 238,
}
INPUT_WIDTHS = {
    2: 24, 5: 64, 200: 16, 201: 24, 202: 384, 203: 384, 204: 384,
    205: 384, 206: 384, 207: 64, 210: 16, 211: 8, 214: 24, 216: 64,
    218: 24, 219: 64, 220: 64, 221: 64, 222: 384, 223: 384, 224: 384,
    225: 384, 226: 64, 227: 8, 228: 8, 229: 64, 230: 64, 231: 8,
    232: 64, 234: 384, 236: 64,
}
OUTPUT_WIDTHS = {
    **{200 + 4 * k: 24 for k in range(4)},
    **{201 + 4 * k: 384 for k in range(4)},
    **{202 + 4 * k: 8 for k in range(4)},
    **{203 + 4 * k: 16 for k in range(4)},
    224: 24, 226: 64, 228: 64, 232: 8, 234: 8, 236: 64, 238: 384,
}
STREAM_RE = re.compile(r"\b([io])([0-9]+)\[t\]:bv\[([0-9]+)\]")
TOKEN_RE = re.compile(
    r"[io][0-9]+\[t\]:bv\[[0-9]+\]|\{[^{}]+\}:bv\[[0-9]+\]|"
    r"!=|<=|>=|->|&&|\|\||[-+*/%<>=!?:(),]|\b(?:always|min|bv)\b|[0-9]+"
)


def lexical_shape(body: str) -> dict:
    """A conservative lexical proxy, not the unavailable native AST."""
    depth = maximum = 0
    for char in body:
        if char == "(":
            depth += 1
            maximum = max(maximum, depth)
        elif char == ")":
            depth -= 1
            if depth < 0:
                raise ValueError("unbalanced closing parenthesis")
    if depth:
        raise ValueError("unbalanced opening parenthesis")
    refs = [(m.group(1), int(m.group(2)), int(m.group(3))) for m in STREAM_RE.finditer(body)]
    bad_streams = [f"{kind}{number}" for kind, number, _ in refs
                   if (kind == "i" and number not in ALLOWED_INPUTS)
                   or (kind == "o" and number not in EXPECTED_OUTPUTS)]
    if bad_streams:
        raise ValueError(f"undocumented streams: {bad_streams}")
    bad_widths = [
        f"{kind}{number}:bv[{width}]"
        for kind, number, width in refs
        if width != (INPUT_WIDTHS[number] if kind == "i" else OUTPUT_WIDTHS[number])
    ]
    if bad_widths:
        raise ValueError(f"stream width mismatch: {bad_widths}")
    if "[t-" in body or "[t+" in body:
        raise ValueError("temporal lookback/future stream reference is outside the pointwise ABI")
    outputs = {number for kind, number, _ in refs if kind == "o"}
    if outputs != EXPECTED_OUTPUTS:
        raise ValueError(f"output ABI mismatch: missing={sorted(EXPECTED_OUTPUTS - outputs)} extra={sorted(outputs - EXPECTED_OUTPUTS)}")
    tokens = TOKEN_RE.findall(body)
    return {
        "kind": "lexical token/parenthesis proxy; native AST not exposed by tau-nanobind",
        "proxy_ast_nodes": len(tokens),
        "max_parenthesis_depth": maximum,
        "token_count": len(tokens),
        "conjunction_tokens": body.count("&&"),
        "disjunction_tokens": body.count("||"),
        "ternary_tokens": body.count("?"),
        "multiplication_tokens": body.count("*"),
        "division_tokens": body.count("/"),
        "input_streams": sorted({number for kind, number, _ in refs if kind == "i"}),
        "output_streams": sorted(outputs),
        "stream_reference_count": len(refs),
    }


def query(query_id: str, hypothesis: str, conclusion: str, expected: str = "T") -> dict:
    return {
        "id": query_id,
        "hypothesis": hypothesis,
        "conclusion": conclusion,
        "expected": expected,
        "pair_bytes_utf8": len(hypothesis.encode("utf-8")) + len(conclusion.encode("utf-8")),
    }


CASES: list[dict] = []


def add(case_id: str, family: str, description: str, body: str, queries: list[dict]) -> None:
    if any(item["id"] == case_id for item in CASES):
        raise ValueError(f"duplicate case {case_id}")
    raw = body.encode("utf-8")
    shape = lexical_shape(body)
    if len(raw) > 65536:
        raise ValueError(f"{case_id}: byte ceiling exceeded: {len(raw)}")
    if shape["proxy_ast_nodes"] > 8192 or shape["max_parenthesis_depth"] > 128:
        raise ValueError(f"{case_id}: lexical proxy exceeds shape ceilings: {shape}")
    if len(queries) > 64:
        raise ValueError(f"{case_id}: too many queries")
    if any(item["pair_bytes_utf8"] > 8192 for item in queries):
        raise ValueError(f"{case_id}: query pair byte ceiling exceeded")
    if sum(item["pair_bytes_utf8"] for item in queries) > 131072:
        raise ValueError(f"{case_id}: total query byte ceiling exceeded")
    CASES.append({
        "id": case_id,
        "family": family,
        "description": description,
        "origin": "original generator construction" if "_mut_" not in case_id else "local mutation of ../proof.py reference body or ABI pattern",
        "body": body,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes_utf8": len(raw),
        "chars": len(body),
        "shape_proxy": shape,
        "queries": queries,
        "query_pairs_total_bytes_utf8": sum(item["pair_bytes_utf8"] for item in queries),
    })


def fixed_exact(amounts: list[int], recipients: list[str]) -> str:
    pieces: list[str] = []
    for k in range(4):
        if k < len(amounts):
            pieces.extend(P.leg(k, bv(amounts[k], 24), recipients[k]))
        else:
            pieces.extend(P.leg(k, Z24, bv(0, 384), Z8, Z16))
    return " && ".join(pieces)


def arithmetic_chain_value(source: int, config: int, terms: int) -> int:
    """Evaluate the generated unsigned operations for an exact-test hypothesis."""
    mask38 = (1 << 38) - 1
    value = source
    for index in range(terms):
        if index % 3 == 0:
            value = (value + (config + index + 1) // (index + 2)) & mask38
        elif index % 3 == 1:
            value = (value - (source * ((index % 4) + 1)) // (17 + index)) & mask38
        else:
            value = (value + (config * ((index % 5) + 1)) % (19 + index)) & mask38
    return value & ((1 << 24) - 1)


def arithmetic_chain(terms: int) -> tuple[str, str]:
    expression = f"(bv[38]) {I201}"
    for index in range(terms):
        # Add, rotate and divide in widened arithmetic.  This intentionally
        # creates a large normalized arithmetic DAG rather than a flat sum.
        if index % 3 == 0:
            term = f"(((bv[38]) {I210} + {bv(index + 1, 38)}) / {bv(index + 2, 38)})"
            expression = f"(({expression}) + {term})"
        elif index % 3 == 1:
            term = f"(((bv[38]) {I201} * {bv((index % 4) + 1, 38)}) / {bv(17 + index, 38)})"
            expression = f"(({expression}) - {term})"
        else:
            term = f"((((bv[38]) {I210}) * {bv((index % 5) + 1, 38)}) % {bv(19 + index, 38)})"
            expression = f"(({expression}) + {term})"
    return expression, f"(bv[24]) ({expression})"


for terms in (12, 28):
    wide, amount = arithmetic_chain(terms)
    guard = f"{ARRIVAL} && ({I210} <= {bv(31, 16)}) && ({amount} > {Z24})"
    body = branch(guard, action(I214, I216, Z64, legs=[(0, amount, I222)]), no_legs())
    zero_hyp = f"{guard} && ({I201} = {bv(100, 24)}) && ({I210} = {Z16})"
    zero_expected = arithmetic_chain_value(100, 0, terms)
    add(
        f"arith_chain_{terms}", "arithmetic-heavy",
        f"{terms} nested widened add/subtract/multiply/divide/remainder terms feeding leg 0",
        body,
        [
            query("canonical", TRUE, P.canonical_legs()),
            query("zero-config-exact", zero_hyp, P.only_leg0(bv(zero_expected, 24), I222)),
            query("non-arrival-unused", f"!{ARRIVAL}", P.all_unused()),
            query("false-amount-control", zero_hyp, f"({out(0, 0, 24)} != {bv(zero_expected, 24)})", "F"),
        ],
    )


def dnf_case(terms: int) -> None:
    disjuncts = []
    for index in range(terms):
        disjuncts.append(
            f"({ARRIVAL} && ({I210} = {bv(index, 16)}) && "
            f"(({I201} >= {bv(index, 24)}) || ({I211} = {O8})))"
        )
    guard = " || ".join(disjuncts)
    amounts = [11, 22, 33, 34]
    recipients = [I222, I223, I224, I225]
    pay = action(I214, I216, Z64, legs=[(k, bv(amounts[k], 24), recipients[k]) for k in range(4)])
    body = branch(guard, pay, no_legs())
    selected = f"{ARRIVAL} && ({I210} = {bv(terms - 1, 16)}) && ({I201} = {bv(100, 24)})"
    add(
        f"dnf_guard_{terms}", "DNF-like guards",
        f"{terms} disjuncts, each with three comparisons and an inner disjunction; four-leg fan-out",
        body,
        [
            query("canonical", TRUE, P.canonical_legs()),
            query("last-disjunct-exact", selected, fixed_exact(amounts, recipients)),
            query("outside-guard-unused", f"!({guard})", P.all_unused()),
            query("false-total-control", selected, f"({P.total_amount()} != {bv(100, 26)})", "F"),
        ],
    )


for count in (12, 24):
    dnf_case(count)


# Deep formula nesting: one complete ABI action at each level.  No output is
# left implicit, so this also stresses repeated output fan-out under nesting.
nested = no_legs()
for depth in range(24):
    condition = f"{ARRIVAL} && ({I210} = {bv(depth, 16)})"
    recipient = (I222, I223, I224, I225)[depth % 4]
    yes = action(I214, I216, Z64, legs=[(depth % 4, bv(depth + 1, 24), recipient)])
    nested = branch(condition, yes, nested)
deep_hyp = f"{ARRIVAL} && ({I210} = {bv(23, 16)})"
add(
    "nested_actions_24", "deep nesting",
    "24 nested conditionals with a complete 23-output action at every level and rotating legs",
    nested,
    [
        query("canonical", TRUE, P.canonical_legs()),
        query("deepest-exact", deep_hyp, f"({out(3, 0, 24)} = {bv(24, 24)}) && ({out(3, 1, 384)} = {I225}) && ({out(3, 2, 8)} = {P.KIND1})"),
        query("outside-unused", f"!{ARRIVAL}", P.all_unused()),
    ],
)


wide, amount = arithmetic_chain(32)
# Extra condition nesting is independent of the arithmetic nesting.
nested_arithmetic = action(I214, I216, Z64, legs=[(0, amount, I222)])
for index in range(12):
    nested_arithmetic = branch(f"({I210} >= {bv(index, 16)})", nested_arithmetic, no_legs())
body = branch(f"{ARRIVAL} && ({amount} > {Z24})", nested_arithmetic, no_legs())
add(
    "nested_arith_32x12", "deep arithmetic and guard nesting",
    "32 nested widened arithmetic terms below 12 nested guards",
    body,
    [
        query("canonical", TRUE, P.canonical_legs()),
        query("outer-guard-unused", f"!{ARRIVAL}", P.all_unused()),
        query("low-config-unused", f"{ARRIVAL} && ({I210} < {bv(11, 16)})", P.all_unused()),
    ],
)


# Four floor-divided legs exercise output fan-out and conservation under a
# non-divisible source amount.
quarter = f"({I201} / {bv(4, 24)})"
fanout = action(I214, I216, Z64, legs=[(k, quarter, recipient) for k, recipient in enumerate((I222, I223, I224, I225))])
body = branch(f"{ARRIVAL} && ({quarter} > {Z24})", fanout, no_legs())
fanout_exact = " && ".join(f"({out(k, 0, 24)} = {bv(25, 24)})" for k in range(4))
add(
    "fanout4_floor_101", "output fan-out",
    "Four immediate legs all compute floor(source/4); exact 101 case leaves one unit un-routed",
    body,
    [
        query("canonical", TRUE, P.canonical_legs()),
        query("floor-conservation", ARRIVAL, f"({P.total_amount()}) <= (bv[26]) {I201}"),
        query("exact-101", f"{ARRIVAL} && ({I201} = {bv(101, 24)})", fanout_exact + f" && ({P.total_amount()} = {bv(100, 26)})"),
        query("non-arrival-unused", f"!{ARRIVAL}", P.all_unused()),
    ],
)


# A moderate rule with 12 install query pairs isolates many-query tail cost
# from the deep arithmetic and DNF cases above.
draw_guard = f"{REQUEST} && ({I202} = {I222})"
full_pay = action(I214, I216, Z64, legs=[(0, I201, I203)])
partial_pay = action(I214, I216, Z64, legs=[(0, I2, I203)])
body = branch(
    draw_guard,
    branch(
        f"({I201} <= {I2})",
        branch(f"({I201} > {Z24})", full_pay, no_legs()),
        branch(f"({I2} > {Z24})", partial_pay, no_legs()),
    ),
    no_legs(),
)
paid = f"{draw_guard} && ({out(0, 0, 24)} > {Z24})"
exact_full_hyp = f"{draw_guard} && ({I201} = {bv(40, 24)}) && ({I2} = {bv(100, 24)})"
exact_partial_hyp = f"{draw_guard} && ({I201} = {bv(80, 24)}) && ({I2} = {bv(30, 24)})"
many_queries = [
    query("q01-canonical", TRUE, P.canonical_legs()),
    query("q02-total-source", TRUE, f"({P.total_amount()}) <= (bv[26]) {I2}"),
    query("q03-pay-request", paid, f"({out(0, 0, 24)} <= {I201})"),
    query("q04-pay-holding", paid, f"({out(0, 0, 24)} <= {I2})"),
    query("q05-recipient", paid, P.only_leg0(recipient=I203)),
    query("q06-wrong-party", f"{REQUEST} && !({I202} = {I222})", P.all_unused()),
    query("q07-non-request", f"!{REQUEST}", P.all_unused()),
    query("q08-exact-full", exact_full_hyp, P.only_leg0(bv(40, 24), I203)),
    query("q09-exact-partial", exact_partial_hyp, P.only_leg0(bv(30, 24), I203)),
    query("q10-terminal-zero", TRUE, f"({O236} = {Z64}) && ({O238} = {bv(0, 384)})"),
    query("q11-false-full-control", exact_full_hyp, f"({out(0, 0, 24)} != {bv(40, 24)})", "F"),
    query("q12-false-party-control", exact_full_hyp, f"({out(0, 1, 384)} != {I203})", "F"),
]
add("many_queries_12", "many query pairs", "Moderate two-way payment rule with 12 independent history/condition pairs", body, many_queries)


# Split mutations.
split4_pay = action(I214, I216, Z64, legs=[
    (0, bv(100, 24), I222), (1, bv(200, 24), I223),
    (2, bv(300, 24), I224), (3, bv(400, 24), I225),
])
split4_hold = action(I214, I216, Z64, legs=[(0, bv(250, 24), I222, bv(2, 8), I210)])
split4_case = f"{ARRIVAL} && ({I201} = {bv(1000, 24)}) && ({I211} = {Z8})"
split4_hold_case = f"{ARRIVAL} && ({I201} = {bv(1000, 24)}) && ({I211} = {O8}) && ({I210} >= {bv(1, 16)}) && ({I210} <= {bv(15, 16)})"
body = branch(split4_case, split4_pay, branch(split4_hold_case, split4_hold, no_legs()))
add(
    "split_mut_four_way", "split mutation",
    "Four-way 100/200/300/400 immediate split plus a separate 250 holding branch",
    body,
    [
        query("canonical", TRUE, P.canonical_legs()),
        query("four-way-exact", split4_case, fixed_exact([100, 200, 300, 400], [I222, I223, I224, I225])),
        query("four-way-conserved", split4_case, f"({P.total_amount()} = {bv(1000, 26)})"),
        query("other-unused", f"!({split4_case}) && !({split4_hold_case})", P.all_unused()),
    ],
)

split_gate = f"!{ARRIVAL} || ({I227} = {bv(7, 8)})"
body = branch(split_gate, P.split_body(), no_legs())
gated_pay = f"{ARRIVAL} && ({I227} = {bv(7, 8)}) && ({I201} = {bv(100, 24)}) && ({I211} = {Z8})"
add(
    "split_mut_nested_gate", "split mutation",
    "Reference split body below an additional arrival gate using i227; blocked arrivals write no legs",
    body,
    [
        query("canonical", TRUE, P.canonical_legs()),
        query("gated-original-split", gated_pay, f"({P.total_amount()} = {bv(100, 26)}) && ({out(0, 0, 24)} = {bv(20, 24)}) && ({out(1, 0, 24)} = {bv(30, 24)}) && ({out(2, 0, 24)} = {bv(50, 24)})"),
        query("closed-gate-unused", f"{ARRIVAL} && !({I227} = {bv(7, 8)})", P.all_unused()),
    ],
)


# Allowance mutations.
body = P.allowance_body().replace("604800", "1209600")
add(
    "allowance_mut_biweekly", "allowance mutation",
    "Reference allowance arithmetic with every 604800-second week changed to 1209600 seconds",
    body,
    [
        query("canonical", TRUE, P.canonical_legs()),
        query("total-source", TRUE, f"({P.total_amount()}) <= (bv[26]) {I2}"),
        query("created-terminal", CREATED, f"{P.all_unused()} && ({O236} = ({I207} + {I220}))"),
        query("wrong-party-control", f"{REQUEST} && !({I202} = {I222})", f"({out(0, 0, 24)} > {Z24})", "F"),
    ],
)

allow2_guard = (
    f"{REQUEST} && ({I202} = {I222}) && ({I201} > {bv(1, 24)}) && ({I201} <= {I2}) && "
    f"({I214} <= {I218}) && ({I201} <= ({I218} - {I214}))"
)
half = f"({I201} / {bv(2, 24)})"
remainder = f"({I201} - {half})"
allow2_pay = action(f"({I214} + {I201})", I216, Z64, legs=[(0, half, I203), (1, remainder, I222)])
body = branch(allow2_guard, allow2_pay, no_legs())
allow2_exact = f"{allow2_guard} && ({I201} = {bv(41, 24)}) && ({I2} = {bv(100, 24)}) && ({I214} = {bv(10, 24)}) && ({I218} = {bv(100, 24)})"
add(
    "allowance_mut_two_leg", "allowance mutation",
    "Single-draw cap rule fans an odd request into floor(request/2) and the remainder across two legs",
    body,
    [
        query("canonical", TRUE, P.canonical_legs()),
        query("odd-exact", allow2_exact, f"({out(0, 0, 24)} = {bv(20, 24)}) && ({out(1, 0, 24)} = {bv(21, 24)}) && ({P.total_amount()} = {bv(41, 26)})"),
        query("cap-bound", TRUE, f"({P.total_amount()}) <= (bv[26]) ({I218} - {I214})"),
        query("outside-unused", f"!({allow2_guard})", P.all_unused()),
    ],
)


# Rent mutations.
body = P.rent_body().replace("86400", "43200")
add(
    "rent_mut_half_day", "rent mutation",
    "Reference rent body with every 86400-second day constant changed to 43200 seconds",
    body,
    [
        query("canonical", TRUE, P.canonical_legs()),
        query("created-wake", CREATED, f"{P.all_unused()} && ({O226} = {Z64}) && ({O228} = {I220})"),
        query("total-source", TRUE, f"({P.total_amount()}) <= (bv[26]) {I2}"),
        query("zero-wake-control", f"{DUE} && ({I236} = {Z64}) && ({I216} != {I226})", f"({out(0, 0, 24)} > {Z24})", "F"),
    ],
)

rent_gate = f"{CREATED} || ({I227} = {bv(3, 8)})"
body = branch(rent_gate, P.rent_body(), no_legs(I214, I216, I236))
blocked_due = f"{DUE} && !({I227} = {bv(3, 8)}) && ({I236} != {Z64}) && ({I5} >= {I236}) && ({I216} != {I226})"
add(
    "rent_mut_nested_gate", "rent mutation",
    "Reference rent body below a created-or-i227 gate; blocked due events preserve the stored wake",
    body,
    [
        query("canonical", TRUE, P.canonical_legs()),
        query("blocked-preserves", blocked_due, f"{P.all_unused()} && ({O226} = {I216}) && ({O228} = {I236})"),
        query("created-still-wakes", CREATED, f"{P.all_unused()} && ({O228} = {I220})"),
        query("total-source", TRUE, f"({P.total_amount()}) <= (bv[26]) {I2}"),
    ],
)


# Royalty mutations.
def royalty_pay(share: str, recipient: str = I222) -> str:
    narrowed = f"(bv[24]) ({share})"
    positive = f"({share}) > {bv(0, 38)} && ({narrowed}) > {Z24}"
    return branch(positive, action(I214, I216, Z64, legs=[(0, narrowed, recipient)]), no_legs())


combined_bps = f"((bv[38]) {I210} + (bv[38]) {I211})"
share = f"((bv[38]) {I201} * {combined_bps}) / {bv(10000, 38)}"
body = branch(ARRIVAL, royalty_pay(share), no_legs())
royalty_exact = f"{ARRIVAL} && ({I201} = {bv(101, 24)}) && ({I210} = {bv(1995, 16)}) && ({I211} = {bv(5, 8)})"
add(
    "royalty_mut_dual_rate", "royalty mutation",
    "Widened arrival times the sum of 16-bit and 8-bit basis-point fields, divided by 10000",
    body,
    [
        query("canonical", TRUE, P.canonical_legs()),
        query("combined-bound", f"{ARRIVAL} && ({combined_bps} <= {bv(9999, 38)})", f"({out(0, 0, 24)} <= {I201})"),
        query("exact-combined-2000", royalty_exact, P.only_leg0(bv(20, 24), I222)),
        query("non-arrival-unused", f"!{ARRIVAL}", P.all_unused()),
    ],
)

share0 = f"((bv[38]) {I201} * (bv[38]) {I210}) / {bv(10000, 38)}"
share1 = f"((bv[38]) {I201} * ((bv[38]) {I210} * {bv(2, 38)})) / {bv(10000, 38)}"
mode0 = f"({I211} = {Z8}) && ({I227} >= {bv(1, 8)})"
mode1 = f"({I211} = {O8}) && ({I227} <= {bv(31, 8)})"
dnf = f"{ARRIVAL} && (({mode0}) || ({mode1}))"
body = branch(dnf, branch(mode1, royalty_pay(share1, I223), royalty_pay(share0, I222)), no_legs())
royalty_dnf_exact = f"{dnf} && ({I201} = {bv(101, 24)}) && ({I210} = {bv(1000, 16)}) && ({I211} = {O8}) && ({I227} = {bv(31, 8)})"
add(
    "royalty_mut_dnf_modes", "royalty mutation",
    "DNF mode guard selects ordinary or doubled wide-bps arithmetic and different recipients",
    body,
    [
        query("canonical", TRUE, P.canonical_legs()),
        query("mode1-exact", royalty_dnf_exact, P.only_leg0(bv(20, 24), I223)),
        query("outside-unused", f"!({dnf})", P.all_unused()),
        query("false-recipient-control", royalty_dnf_exact, f"({out(0, 1, 384)} != {I223})", "F"),
    ],
)


def main() -> None:
    payload = {
        "schema": "b01-v5-adversarial-stress-corpus-v1",
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "generator": "stress_generator.py",
        "source_abi": "../proof.py read-only; explicit local reference mutations only",
        "competitor_texts_used": False,
        "case_count": len(CASES),
        "query_count": sum(len(case["queries"]) for case in CASES),
        "screen_observations": {
            "text_bytes_max": 65536,
            "native_ast_nodes_max": 8192,
            "native_ast_depth_max": 128,
            "native_ast_available": False,
            "proxy_note": "proxy_ast_nodes and max_parenthesis_depth are lexical observations, not proof of the native AST count or depth",
            "query_pairs_max": 64,
            "query_pair_bytes_max": 8192,
            "query_pairs_total_bytes_max": 131072,
        },
        "cases": CASES,
    }
    destination = ROOT / "stress_corpus.json"
    destination.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({
        "output": str(destination),
        "case_count": payload["case_count"],
        "query_count": payload["query_count"],
        "direct_operation_count": len(CASES) + payload["query_count"],
        "max_text_bytes": max(case["bytes_utf8"] for case in CASES),
        "max_proxy_ast_nodes": max(case["shape_proxy"]["proxy_ast_nodes"] for case in CASES),
        "max_parenthesis_depth": max(case["shape_proxy"]["max_parenthesis_depth"] for case in CASES),
    }, indent=2))


if __name__ == "__main__":
    main()
