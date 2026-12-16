"""Real Tau v0.8.6 evidence for the Bounty 01 v5 four-leg ABI.

Run with the official tau-nanobind binding.  The script writes only beside itself:
proof_results.json, proof_evidence.md and proof_checks.jsonl.  On InstaBox use
--output-prefix /data/home/b01v5/agentproof_ to keep its files collision-free.
"""

import argparse
import importlib.metadata
import hashlib
import json
import os
import pathlib
import platform
import sys
import time

import tau

ROOT = pathlib.Path(__file__).resolve().parent
RESULTS = []
TEXTS = []
PREFIX = str(ROOT / "proof_")


def bv(n, w):
    return f"{{ {n} }}:bv[{w}]"


def iv(n, w):
    return f"i{n}[t]:bv[{w}]"


def ov(n, w):
    return f"o{n}[t]:bv[{w}]"


Z8, O8 = bv(0, 8), bv(1, 8)
Z16, Z24, Z64 = bv(0, 16), bv(0, 24), bv(0, 64)
KIND1 = bv(1, 8)

I2, I5 = iv(2, 24), iv(5, 64)
I200, I201, I202, I203 = iv(200, 16), iv(201, 24), iv(202, 384), iv(203, 384)
I204, I205, I206, I207 = iv(204, 384), iv(205, 384), iv(206, 384), iv(207, 64)
I210, I211, I214, I216 = iv(210, 16), iv(211, 8), iv(214, 24), iv(216, 64)
I218, I219, I220, I221 = iv(218, 24), iv(219, 64), iv(220, 64), iv(221, 64)
I222, I223, I224, I225 = (iv(n, 384) for n in (222, 223, 224, 225))
I226, I227, I228 = iv(226, 64), iv(227, 8), iv(228, 8)
I229, I230, I231 = iv(229, 64), iv(230, 64), iv(231, 8)
I232, I234 = iv(232, 64), iv(234, 384)
# Input map addition: i236 is the source holding's current stored ordinary wake.
# It is distinct from i216 (reg1), i220 (first due/time-of-day) and i232 (terminal_at).
I236 = iv(236, 64)
O224, O226, O228, O232, O234 = ov(224, 24), ov(226, 64), ov(228, 64), ov(232, 8), ov(234, 8)
O236, O238 = ov(236, 64), ov(238, 384)

ARRIVAL = f"({I200} = {bv(1, 16)})"
REQUEST = f"({I200} = {bv(2, 16)})"
DUE = f"({I200} = {bv(3, 16)})"
CREATED = f"({I200} = {bv(4, 16)})"
TRUE = f"({O8} = {O8})"


def out(k, offset, width):
    return ov(200 + 4 * k + offset, width)


def leg(k, amount, recipient, kind=KIND1, slot=Z16):
    return [
        f"({out(k, 0, 24)} = {amount})",
        f"({out(k, 1, 384)} = {recipient})",
        f"({out(k, 2, 8)} = {kind})",
        f"({out(k, 3, 16)} = {slot})",
    ]


def action(r0, r1, wake, close=Z8, refuse=Z8, legs=(), terminal_at=Z64, terminal_recipient=bv(0, 384)):
    parts = []
    used = {spec[0] for spec in legs}
    for spec in legs:
        k, amount, recipient = spec[:3]
        kind = spec[3] if len(spec) > 3 else KIND1
        slot = spec[4] if len(spec) > 4 else Z16
        parts.extend(leg(k, amount, recipient, kind, slot))
    for k in range(4):
        if k not in used:
            parts.extend(leg(k, Z24, bv(0, 384), Z8, Z16))
    parts.extend([
        f"({O224} = {r0})", f"({O226} = {r1})", f"({O228} = {wake})",
        f"({O232} = {close})", f"({O234} = {refuse})",
        f"({O236} = {terminal_at})", f"({O238} = {terminal_recipient})",
    ])
    return " && ".join(parts)


def no_legs(r0=I214, r1=I216, wake=Z64, close=Z8, terminal_at=Z64, terminal_recipient=bv(0, 384)):
    return action(r0, r1, wake, close, terminal_at=terminal_at, terminal_recipient=terminal_recipient)


def branch(condition, yes, no):
    return f"({condition} ? ( {yes} ) : ( {no} ))"


def split_body():
    # Mode 0 is the concrete three-recipient immediate split.  Mode 1 composes
    # with an allowance holding: 200 of 1,000 goes under the valid signed slot.
    # The host leaves 800 as net free credit and runs that slot's created step.
    pay_case = f"{ARRIVAL} && ({I201} = {bv(100, 24)}) && ({I211} = {Z8})"
    valid_slot = f"({I210} >= {bv(1, 16)}) && ({I210} <= {bv(15, 16)})"
    hold_case = f"{ARRIVAL} && ({I201} = {bv(1000, 24)}) && ({I211} = {O8}) && ({valid_slot})"
    pay = action(I214, I216, Z64, legs=[
        (0, bv(20, 24), I222),
        (1, bv(30, 24), I223),
        (2, bv(50, 24), I224),
    ])
    hold = action(I214, I216, Z64, legs=[(0, bv(200, 24), I222, bv(2, 8), I210)])
    return branch(pay_case, pay, branch(hold_case, hold, no_legs()))


def royalty_share():
    # 24 bits times a configured <=9999 basis-point value fits in 38 bits.
    return (
        f"((bv[38]) {I201} * (bv[38]) {I210}) / {bv(10000, 38)}"
    )


def royalty_body():
    share = royalty_share()
    narrowed = f"(bv[24]) ({share})"
    pay = action(I214, I216, Z64, legs=[(0, narrowed, I222)])
    # The second test also keeps kind 1 canonical for unconfigured, overflowing
    # inputs.  Signed install configuration still restricts bps to 0..9999.
    positive = f"({share}) > {bv(0, 38)} && ({narrowed}) > {Z24}"
    on_arrival = branch(positive, pay, no_legs())
    return branch(ARRIVAL, on_arrival, no_legs())


def allowance_body():
    week = f"(({I5} - {I207}) / {bv(604800, 64)})"
    terminal = f"({I207} + {I220})"
    draw_cond = (
        f"{REQUEST} && ({I202} = {I222}) && "
        f"(({I207} + {I219}) >= {I207}) && "
        f"({I5} >= ({I207} + {I219})) && ({I5} < {I232})"
    )

    def draw(pay, newreg):
        positive = action(newreg, week, Z64, legs=[(0, pay, I203)])
        zero = no_legs(newreg, week, Z64)
        return branch(f"({pay}) > {Z24}", positive, zero)

    # Same selection as v4, now using leg 0 and preserving the other three legs.
    a = draw(I201, I201)
    b = draw(I2, I2)
    c = draw(I218, I218)
    d = draw(I201, f"({I214} + {I201})")
    e = draw(I2, f"({I214} + {I2})")
    f = draw(f"({I218} - {I214})", I218)
    exhausted = no_legs(I214, I216, Z64)
    new_week = (
        f"({week} != {I216}) ? ( "
        f"({I201} <= {I218}) ? ( ({I201} <= {I2}) ? ( {a} ) : ( {b} ) ) "
        f": ( ({I218} <= {I2}) ? ( {c} ) : ( {b} ) ) "
        f") : ( "
        f"({I214} <= {I218}) ? ( "
        f"({I201} <= ({I218} - {I214})) ? ( ({I201} <= {I2}) ? ( {d} ) : ( {e} ) ) "
        f": ( (({I218} - {I214}) <= {I2}) ? ( {f} ) : ( {e} ) ) "
        f") : ( {exhausted} ) )"
    )
    # Terminal return is generic host escrow behavior, not a due Tau evaluation.
    # Created records its immutable terminal fields and sets no ordinary wake.
    created_payer = no_legs(Z24, Z64, Z64, terminal_at=terminal, terminal_recipient=I206)
    created_owner = no_legs(Z24, Z64, Z64, terminal_at=terminal, terminal_recipient=I204)
    created = branch(f"({I211} = {O8})", created_payer, created_owner)
    ordinary = branch(draw_cond, new_week, no_legs(I214, I216, Z64))
    return branch(CREATED, created, ordinary)


def rent_current_due():
    anchor = f"min((bv[64]) {I210}, (bv[64]) {I228})"
    return f"({I229} + ({anchor} - {bv(1, 64)}) * {bv(86400, 64)} + ({I220} % {bv(86400, 64)}))"


def rent_next_due():
    anchor = f"min((bv[64]) {I210}, (bv[64]) {I231})"
    return f"({I230} + ({anchor} - {bv(1, 64)}) * {bv(86400, 64)} + ({I220} % {bv(86400, 64)}))"


def rent_body():
    # i236 is the stored ordinary wake.  A payable wake must belong to the
    # current header month [i229,i230), be due, and name an unpaid month.
    # An expired wake never pays: it advances only to this month's clamped anchor.
    current, nxt = rent_current_due(), rent_next_due()
    due = (
        f"{DUE} && ({I236} != {Z64}) && ({I229} <= {I236}) && ({I236} < {I230}) && "
        f"({I5} >= {I236}) && ({I216} != {I226})"
    )
    expired = f"{DUE} && ({I236} != {Z64}) && ({I236} < {I229})"
    funded = f"({I2} >= {I218}) && ({I218} > {Z24})"
    pay = action(I214, I226, nxt, legs=[(0, I218, I222)])
    # A current-month short balance retries the identical occurrence and wake.
    short = no_legs(I214, I216, I236)
    skip_expired = no_legs(I214, I216, current)
    created = no_legs(Z24, Z64, I220)
    default = no_legs(I214, I216, I236)
    ordinary = branch(expired, skip_expired, branch(due, branch(funded, pay, short), default))
    return branch(CREATED, created, ordinary)


def canonical_legs():
    checks = []
    for k in range(4):
        a, r, kind, slot = (out(k, 0, 24), out(k, 1, 384), out(k, 2, 8), out(k, 3, 16))
        unused = f"({kind} = {Z8})"
        unused_fields = f"({a} = {Z24}) && ({r} = {bv(0, 384)}) && ({slot} = {Z16})"
        immediate = f"({kind} = {KIND1})"
        holding = f"({kind} = {bv(2, 8)})"
        checks.append(
            f"({unused} -> ({unused_fields})) && "
            f"({immediate} -> (({a} > {Z24}) && ({slot} = {Z16}))) && "
            f"({holding} -> (({a} > {Z24}) && ({slot} >= {bv(1, 16)}) && ({slot} <= {bv(15, 16)}))) && "
            f"({kind} <= {bv(2, 8)})"
        )
    return " && ".join(checks)


def total_amount():
    # Every leg is disjoint bitvector output; widening prevents addition overflow.
    return " + ".join(f"(bv[26]) {out(k, 0, 24)}" for k in range(4))


def only_leg0(amount=None, recipient=None, close=None):
    c = [f"({out(0, 2, 8)} = {KIND1})", f"({out(0, 3, 16)} = {Z16})"]
    if amount is not None:
        c.append(f"({out(0, 0, 24)} = {amount})")
    if recipient is not None:
        c.append(f"({out(0, 1, 384)} = {recipient})")
    for k in range(1, 4):
        c.append(f"({out(k, 2, 8)} = {Z8})")
    if close is not None:
        c.append(f"({O232} = {close})")
    return " && ".join(c)


def all_unused():
    return " && ".join(f"({out(k, 2, 8)} = {Z8})" for k in range(4))


def realizable(text, name):
    run("realizable", text, f"{name} realizable", f"always ( {RULES[text]()} )", "T")


def valid(text, name, hypothesis, conclusion, expected="T"):
    body = RULES[text]()
    formula = f"always ( ({body}) -> ( ({hypothesis}) -> ({conclusion}) ) )"
    run("valid", text, name, formula, expected, hypothesis, conclusion)


def run(kind, text, name, formula, expected, hypothesis="", conclusion=""):
    started = time.perf_counter()
    error = ""
    try:
        result = tau.realizable(formula) if kind == "realizable" else tau.valid(formula)
        actual = None if result.value is None else ("T" if result.value else "F")
        report = str(result.report)
    except Exception as exc:  # retain a machine-readable failure and continue other checks
        actual = None
        report = ""
        error = f"{type(exc).__name__}: {exc}"
    seconds = time.perf_counter() - started
    row = {
        "kind": kind, "text": text, "name": name, "expected": expected,
        "actual": actual, "seconds": round(seconds, 6), "formula": formula,
        "hypothesis": hypothesis, "conclusion": conclusion,
        "report": report, "error": error,
    }
    RESULTS.append(row)
    append_jsonl(row)
    print(f"{name}: expected={expected} actual={actual} {seconds:.3f}s" + (f" ERROR {error}" if error else ""), flush=True)
    if actual is None and report:
        print(report[-1500:], flush=True)


def append_jsonl(row):
    with open(PREFIX + "checks.jsonl", "a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")


def define_checks():
    realizable("split", "split")
    case = f"{ARRIVAL} && ({I201} = {bv(100, 24)}) && ({I211} = {Z8})"
    valid_slot = f"({I210} >= {bv(1, 16)}) && ({I210} <= {bv(15, 16)})"
    hold_case = f"{ARRIVAL} && ({I201} = {bv(1000, 24)}) && ({I211} = {O8}) && ({valid_slot})"
    exact = " && ".join(
        leg(0, bv(20, 24), I222) + leg(1, bv(30, 24), I223) + leg(2, bv(50, 24), I224) + leg(3, Z24, bv(0, 384), Z8, Z16)
    )
    valid("split", "split mode 0 exact 20/30/50 legs in one evaluation", case, exact)
    valid("split", "split total equals source", case, f"({total_amount()}) = (bv[26]) {I201}")
    same = f"{case} && ({I222} = {I223}) && ({I223} = {I224})"
    valid("split", "split duplicate recipients still conserve 100", same,
          f"({total_amount()} = {bv(100, 26)}) && ({out(0, 0, 24)} = {bv(20, 24)}) && ({out(1, 0, 24)} = {bv(30, 24)}) && ({out(2, 0, 24)} = {bv(50, 24)})")
    mixed_exact = " && ".join(
        leg(0, bv(200, 24), I222, bv(2, 8), I210) +
        [f"({out(k, 2, 8)} = {Z8})" for k in range(1, 4)]
    )
    valid("split", "split mode 1 exact kind2 allowance holding leg", hold_case, mixed_exact)
    valid("split", "split mode 1 total 200 <= 1000 and net 800", hold_case,
          f"({total_amount()} = {bv(200, 26)}) && ((bv[26]) {I201} - ({total_amount()}) = {bv(800, 26)})")
    valid("split", "split other amounts events and modes have no legs", f"!({case}) && !({hold_case})",
          f"{all_unused()} && ({O232} = {Z8}) && ({O234} = {Z8})")
    valid("split", "split canonical legs", TRUE, canonical_legs())
    valid("split", "split terminal outputs always zero", TRUE, f"({O236} = {Z64}) && ({O238} = {bv(0, 384)})")
    valid("split", "split false total control", case, f"({total_amount()}) != {bv(100, 26)}", "F")
    valid("split", "split false refusal control", case, f"({O234} = {O8})", "F")

    realizable("allowance", "allowance")
    draw = f"{REQUEST} && ({I202} = {I222}) && (({I207} + {I219}) >= {I207}) && ({I5} >= ({I207} + {I219})) && ({I5} < {I232})"
    paid_draw = f"({draw}) && ({out(0, 0, 24)} > {Z24})"
    valid("allowance", "allowance canonical legs", TRUE, canonical_legs())
    valid("allowance", "allowance terminal outputs zero outside created", f"!{CREATED}", f"({O236} = {Z64}) && ({O238} = {bv(0, 384)})")
    valid("allowance", "allowance total never exceeds holding", TRUE, f"({total_amount()}) <= (bv[26]) {I2}")
    valid("allowance", "allowance pay <= request", paid_draw, f"({out(0, 0, 24)} <= {I201})")
    valid("allowance", "allowance pay <= holding", paid_draw, f"({out(0, 0, 24)} <= {I2})")
    valid("allowance", "allowance same-week cap and counter", f"({paid_draw}) && ({O226} = {I216})",
          f"({O224} <= {I218}) && ({O224} >= {I214}) && (({O224} - {I214}) = {out(0, 0, 24)})")
    valid("allowance", "allowance new-week reset", f"({paid_draw}) && ({O226} != {I216})",
          f"({O224} = {out(0, 0, 24)}) && ({O224} <= {I218})")
    valid("allowance", "allowance request recipient and immediate kind", paid_draw,
          only_leg0(recipient=I203))
    lock_boundary = (
        f"{REQUEST} && ({I202} = {I222}) && ({I207} = {Z64}) && ({I219} = {bv(100, 64)}) && "
        f"({I220} = {bv(1000, 64)}) && ({I232} = {bv(1000, 64)}) && ({I5} = {bv(100, 64)}) && ({I201} = {bv(40, 24)}) && "
        f"({I218} = {bv(100, 24)}) && ({I2} = {bv(500, 24)}) && ({I214} = {Z24}) && ({I216} = {Z64})"
    )
    valid("allowance", "allowance exact lock boundary pays 40", lock_boundary,
          only_leg0(bv(40, 24), I203) + f" && ({O224} = {bv(40, 24)})")
    cap_case = (
        f"{REQUEST} && ({I202} = {I222}) && ({I207} = {Z64}) && ({I219} = {Z64}) && "
        f"({I220} = {bv(1000, 64)}) && ({I232} = {bv(1000, 64)}) && ({I5} = {bv(100, 64)}) && ({I201} = {bv(50, 24)}) && "
        f"({I218} = {bv(100, 24)}) && ({I2} = {bv(500, 24)}) && ({I214} = {bv(80, 24)}) && ({I216} = {Z64})"
    )
    valid("allowance", "allowance same-week remaining cap pays 20", cap_case,
          only_leg0(bv(20, 24), I203) + f" && ({O224} = {bv(100, 24)})")
    valid("allowance", "allowance created sets terminal and no ordinary wake", CREATED,
          f"{all_unused()} && ({O224} = {Z24}) && ({O226} = {Z64}) && ({O228} = {Z64}) && "
          f"({O232} = {Z8}) && ({O234} = {Z8}) && ({O236} = ({I207} + {I220}))")
    valid("allowance", "allowance created mode 1 terminal recipient is payer", f"{CREATED} && ({I211} = {O8})",
          f"({O238} = {I206})")
    valid("allowance", "allowance created other modes terminal recipient is owner", f"{CREATED} && !({I211} = {O8})",
          f"({O238} = {I204})")
    valid("allowance", "allowance wrong-party draw control", f"{REQUEST} && !({I202} = {I222})", f"({out(0, 0, 24)} > {Z24})", "F")
    valid("allowance", "allowance early-draw control", f"{REQUEST} && ({I202} = {I222}) && ({I5} < ({I207} + {I219}))", f"({out(0, 0, 24)} > {Z24})", "F")
    valid("allowance", "allowance wrapped-lock overflow control", f"{REQUEST} && ({I202} = {I222}) && (({I207} + {I219}) < {I207})", f"({out(0, 0, 24)} > {Z24})", "F")
    valid("allowance", "allowance terminal-boundary request control", f"{REQUEST} && ({I202} = {I222}) && ({I5} >= {I232})", f"({out(0, 0, 24)} > {Z24})", "F")

    realizable("rent", "rent")
    current, nxt = rent_current_due(), rent_next_due()
    rent_due = f"{DUE} && ({I236} != {Z64}) && ({I229} <= {I236}) && ({I236} < {I230}) && ({I5} >= {I236}) && ({I216} != {I226})"
    expired = f"{DUE} && ({I236} != {Z64}) && ({I236} < {I229})"
    valid("rent", "rent canonical legs", TRUE, canonical_legs())
    valid("rent", "rent terminal outputs always zero", TRUE, f"({O236} = {Z64}) && ({O238} = {bv(0, 384)})")
    valid("rent", "rent created sets month zero and first wake", CREATED,
          f"{all_unused()} && ({O226} = {Z64}) && ({O228} = {I220}) && ({O232} = {Z8}) && ({O234} = {Z8})")
    valid("rent", "rent valid current-month due pays once and marks month", f"({rent_due}) && ({I2} >= {I218}) && ({I218} > {Z24})",
          only_leg0(I218, I222) + f" && ({O226} = {I226}) && ({O228} = {nxt}) && ({O232} = {Z8})")
    valid("rent", "rent next wake clamps anchor to next month length", f"({rent_due}) && ({I2} >= {I218}) && ({I218} > {Z24}) && ({I210} = {bv(31, 16)}) && ({I231} = {bv(30, 8)}) && ({I230} = {bv(1000000, 64)}) && ({I220} = {bv(90000, 64)})",
          f"({O228} = {bv(1000000 + 29 * 86400 + 3600, 64)})")
    first_wake = (
        f"{DUE} && ({I236} = {bv(90000, 64)}) && ({I5} = {bv(90000, 64)}) && "
        f"({I229} = {Z64}) && ({I230} = {bv(200000, 64)}) && "
        f"({I220} = {bv(90000, 64)}) && ({I216} = {Z64}) && ({I226} = {bv(1, 64)}) && "
        f"({I2} = {bv(500, 24)}) && ({I218} = {bv(100, 24)})"
    )
    valid("rent", "rent first stored wake boundary pays 100", first_wake, only_leg0(bv(100, 24), I222))
    valid("rent", "rent expired occurrence advances only wake", f"({expired}) && ({I210} >= {bv(1, 16)}) && ({I210} <= {bv(31, 16)}) && ({I228} >= {bv(1, 8)}) && ({I228} <= {bv(31, 8)}) && ({I229} <= {bv(1000000000000000, 64)})",
          f"{all_unused()} && ({O224} = {I214}) && ({O226} = {I216}) && ({O228} = {current}) && ({O228} > {I236}) && ({O232} = {Z8})")
    jan31_feb1 = (
        f"{DUE} && ({I236} = {bv(913600, 64)}) && ({I229} = {bv(1000000, 64)}) && "
        f"({I230} = {bv(3419200, 64)}) && ({I5} = {bv(1000001, 64)}) && "
        f"({I210} = {bv(31, 16)}) && ({I228} = {bv(28, 8)}) && ({I220} = {bv(90000, 64)}) && "
        f"({I216} = {bv(24312, 64)}) && ({I226} = {bv(24313, 64)}) && "
        f"({I2} = {bv(500, 24)}) && ({I218} = {bv(100, 24)})"
    )
    valid("rent", "rent Jan31 wake on Feb1 pays zero and does not mark February", jan31_feb1,
          f"{all_unused()} && ({O226} = {bv(24312, 64)}) && ({O226} != {I226}) && ({O228} = {current})")
    valid("rent", "rent short balance preserves occurrence marker and stored wake", f"({rent_due}) && ({I2} < {I218})",
          f"{all_unused()} && ({O224} = {I214}) && ({O226} = {I216}) && ({O228} = {I236}) && ({O232} = {Z8})")
    valid("rent", "rent non-due default preserves marker and stored wake", f"!{CREATED} && !({rent_due}) && !({expired})",
          f"{all_unused()} && ({O224} = {I214}) && ({O226} = {I216}) && ({O228} = {I236}) && ({O232} = {Z8})")
    valid("rent", "rent total never exceeds source", TRUE, f"({total_amount()}) <= (bv[26]) {I2}")
    valid("rent", "rent short-balance payment control", f"({rent_due}) && ({I2} < {I218})", f"({out(0, 0, 24)} > {Z24})", "F")
    valid("rent", "rent zero stored wake payment control", f"{DUE} && ({I236} = {Z64}) && ({I216} != {I226})", f"({out(0, 0, 24)} > {Z24})", "F")
    valid("rent", "rent early stored wake payment control", f"{DUE} && ({I236} != {Z64}) && ({I5} < {I236}) && ({I216} != {I226})", f"({out(0, 0, 24)} > {Z24})", "F")
    valid("rent", "rent repeated-month payment control", f"{DUE} && ({I216} = {I226})", f"({out(0, 0, 24)} > {Z24})", "F")

    realizable("royalty", "royalty")
    share = royalty_share()
    configured = f"({I210} <= {bv(9999, 16)})"
    valid("royalty", "royalty canonical legs", TRUE, canonical_legs())
    valid("royalty", "royalty terminal outputs always zero", TRUE, f"({O236} = {Z64}) && ({O238} = {bv(0, 384)})")
    valid("royalty", "royalty wide-bps amount <= arrival", f"{ARRIVAL} && {configured}", f"({out(0, 0, 24)} <= {I201})")
    valid("royalty", "royalty exact 101 at 2000bp routes 20 and net 81", f"{ARRIVAL} && ({I201} = {bv(101, 24)}) && ({I210} = {bv(2000, 16)})",
          only_leg0(bv(20, 24), I222) + f" && (({I201} - {out(0, 0, 24)}) = {bv(81, 24)})")
    valid("royalty", "royalty zero share has no legs", f"{ARRIVAL} && ({share} = {bv(0, 38)})", all_unused())
    valid("royalty", "royalty non-arrival has no legs", f"!{ARRIVAL}", f"{all_unused()} && ({O232} = {Z8}) && ({O234} = {Z8})")
    valid("royalty", "royalty wrong-share control", f"{ARRIVAL} && ({I201} = {bv(101, 24)}) && ({I210} = {bv(2000, 16)})", f"({out(0, 0, 24)} != {bv(20, 24)})", "F")


RULES = {
    "split": split_body,
    "allowance": allowance_body,
    "rent": rent_body,
    "royalty": royalty_body,
}


def environment():
    try:
        distribution = importlib.metadata.version("tau-nanobind")
    except importlib.metadata.PackageNotFoundError:
        distribution = "unknown"
    return {
        "tau_distribution": distribution,
        "tau_module": str(pathlib.Path(tau.__file__).resolve()),
        "python": sys.version,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "cpu_count": os.cpu_count(),
        "binding_calls": "tau.realizable/tau.valid; result.value True/False/None",
        "engine_pin": "tau-lang v0.8.6 0cfd91ba",
    }


def write_outputs(selected, elapsed, complete):
    text_records = []
    for name in selected:
        body = RULES[name]()
        rows = [r for r in RESULTS if r["text"] == name]
        text_records.append({
            "name": name, "length_chars": len(body), "body": body,
            "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
            "checks": len(rows), "total_seconds": round(sum(r["seconds"] for r in rows), 6),
            "all_expected": all(r["actual"] == r["expected"] for r in rows),
        })
    summaries = [
        {k: row[k] for k in ("kind", "text", "name", "expected", "actual", "seconds", "error")}
        for row in RESULTS
    ]
    slowest = max(summaries, key=lambda r: r["seconds"]) if summaries else None
    expected_f = sum(r["expected"] == "F" for r in RESULTS)
    payload = {
        "schema": "b01-v5-real-engine-proof-v1",
        "complete": complete,
        "all_expected": bool(RESULTS) and all(r["actual"] == r["expected"] for r in RESULTS),
        "environment": environment(),
        "wall_seconds": round(elapsed, 6),
        "engine_seconds": round(sum(r["seconds"] for r in RESULTS), 6),
        "check_count": len(RESULTS),
        "realizable_count": sum(r["kind"] == "realizable" for r in RESULTS),
        "valid_count": sum(r["kind"] == "valid" for r in RESULTS),
        "expected_true_count": sum(r["expected"] == "T" for r in RESULTS),
        "expected_false_control_count": expected_f,
        "unexpected_count": sum(r["actual"] != r["expected"] for r in RESULTS),
        "slowest_check": slowest,
        "texts": [{k: v for k, v in item.items() if k != "body"} for item in text_records],
        "checks": summaries,
        "raw_check_log": pathlib.Path(PREFIX + "checks.jsonl").name,
        "host_evidence_not_formula_evidence": [
            "The host rejects sum(legs)>source and applies all four legs atomically.",
            "Revised terminal ABI: created alone may write o236 terminal_at and o238 terminal_recipient; the host stores them immutably on the new holding.",
            "At terminal_at the generic consensus escrow sweep pays the entire remaining holding directly to terminal_recipient, fee zero, closes it, and performs no Tau evaluation, o5 check or signer check. This is not allowance-specific host logic.",
            "Split mode 1 holds 200 of 1,000 under allowance slot i210 for beneficiary i222; the host leaves 800 as net free credit and runs the referenced allowance slot's created step.",
            "Royalty routing is single-hop: a rule-made credit starts no arrival rule.",
            "Install/config checks reject self-route, invalid destinations, royalty bps>=10000 and rent anchors outside 1..31.",
        ],
    }
    with open(PREFIX + "results.json", "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")

    lines = [
        "# Bounty 01 v5 real-engine evidence draft", "",
        "Local draft only. Not voice-checked and not posted.", "",
        f"Complete run: {complete}. All expected: {payload['all_expected']}.",
        f"Checks: {len(RESULTS)} total, {payload['realizable_count']} realizable, "
        f"{payload['valid_count']} valid, {expected_f} expected-F controls.",
        f"Engine time: {payload['engine_seconds']:.3f}s. Wall time: {elapsed:.3f}s.", "",
        "## Environment", "", "```json", json.dumps(payload["environment"], indent=2), "```", "",
        "## Per-text totals", "",
        "| Text | Characters | Checks | Engine seconds | All expected |", "|---|---:|---:|---:|---|",
    ]
    for item in text_records:
        lines.append(f"| {item['name']} | {item['length_chars']} | {item['checks']} | {item['total_seconds']:.3f} | {item['all_expected']} |")
    lines.extend(["", "## Checks", "", "| Text | Check | Expected | Actual | Seconds |", "|---|---|---|---|---:|"])
    for row in RESULTS:
        lines.append(f"| {row['text']} | {row['name']} | {row['expected']} | {row['actual']} | {row['seconds']:.3f} |")
    lines.extend(["", "## Host facts outside the formulas", ""])
    lines.extend(f"- {item}" for item in payload["host_evidence_not_formula_evidence"])
    lines.extend(["", "## Rule texts", ""])
    for item in text_records:
        lines.extend([f"### {item['name']}", "", f"Length: {item['length_chars']} characters. SHA-256: `{item['sha256']}`.", "", "```tau", f"always ( {item['body']} ).", "```", ""])
    with open(PREFIX + "evidence.md", "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))
    return payload


def main():
    global PREFIX
    parser = argparse.ArgumentParser()
    parser.add_argument("--text", action="append", choices=sorted(RULES), help="run only this text; repeatable")
    parser.add_argument("--output-prefix", default=PREFIX)
    args = parser.parse_args()
    PREFIX = args.output_prefix
    selected = args.text or list(RULES)
    # A fresh invocation is a fresh proof.  Per-check JSONL is also a crash record.
    for suffix in ("checks.jsonl", "results.json", "evidence.md"):
        try:
            os.remove(PREFIX + suffix)
        except FileNotFoundError:
            pass
    started = time.perf_counter()
    define_checks() if not args.text else define_selected(selected)
    elapsed = time.perf_counter() - started
    payload = write_outputs(selected, elapsed, True)
    print(json.dumps({k: payload[k] for k in (
        "complete", "all_expected", "check_count", "unexpected_count", "engine_seconds", "wall_seconds", "slowest_check"
    )}, indent=2), flush=True)
    if not payload["all_expected"]:
        raise SystemExit(1)


def define_selected(selected):
    # Filtering by name keeps one ordered definition list as the source of truth.
    original_realizable, original_valid = globals()["realizable"], globals()["valid"]
    globals()["realizable"] = lambda text, name: original_realizable(text, name) if text in selected else None
    globals()["valid"] = lambda text, name, h, c, expected="T": original_valid(text, name, h, c, expected) if text in selected else None
    try:
        define_checks()
    finally:
        globals()["realizable"], globals()["valid"] = original_realizable, original_valid


if __name__ == "__main__":
    main()
