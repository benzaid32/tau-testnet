"""Real-engine proof for the Bounty 01 v3 payment rule.

The design says one Tau clause decides payments, holds, the next due point and
the close. This file proves the engine can express those outputs on the real
tau-lang build, not on a mock.

The clauses here use a compact stream map. The exact stream numbers are the
maintainer's to assign; the point is the operations and the output shape:

    i1  gross credit or draw amount          bv[24]
    i3  released held balance                bv[24]
    i5  block time                           bv[64]
    i7  trigger (0 execute, 1 due, 2 credit) bv[8]
    i9  paid in this period                  bv[24]

    o30 owner release or draw amount         bv[24]
    o31 slot 1 payment or refund             bv[24]
    o32 slot 2 payment                       bv[24]
    o38 close flag                           bv[8]
    o39 hold amount                          bv[24]
    o41 next due time                        bv[64]

The owner's net on a credit is the gross minus the payments and the hold. The
clause does not write the net; the host keeps it as free balance.

No host branch decides the split. The clause text does.
"""
import json
import os
import subprocess
import sys

import pytest


def _native_available():
    try:
        import tau_native
        tau_native.load_tau_module()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _native_available(),
    reason="native tau module not importable",
)

SENTINEL = "PAYMENT_PROOF "
START = 1796083200      # 2026-12-01 00:00 UTC
DEADLINE = 1798675200   # 2026-12-31 00:00 UTC
WEEK = 604800

_PREAMBLE = '''
import json, os, sys, tempfile
os.environ.setdefault("TAU_ENV", "test")
os.environ["TAU_DB_PATH"] = os.environ.get("PROOF_DB", "proof.db")

import tau_native

SENTINEL = "PAYMENT_PROOF "
ROUTER = "((!(i0[t] = 0)) ? ( u[t] = i0[t] && o0[t] = 0 ) : o0[t] = 1)"
boot = tempfile.NamedTemporaryFile("w", suffix=".tau", delete=False)
boot.write(ROUTER + "\\n")
boot.close()
iface = tau_native.TauInterface(boot.name)


def apply_rule(text):
    return iface.communicate(rule_text=text, target_output_stream_index=0)


def step(inputs):
    return iface.communicate_multi(input_stream_values=inputs)


def emit(obj):
    print(SENTINEL + json.dumps(obj))
    sys.stdout.flush()
    os._exit(0)
'''

ROUTE = (
    "always ("
    " ( i7[t]:bv[8] = { #x02 }:bv[8] ) "
    " ? ( o31[t]:bv[24] = (i1[t]:bv[24] / { #x000005 }:bv[24]) ) "
    " : ( o31[t]:bv[24] = { #x000000 }:bv[24] )"
    ")."
)

ROUTE_ROYALTY = (
    "always ("
    " ( i7[t]:bv[8] = { #x02 }:bv[8] ) "
    " ? ( o31[t]:bv[24] = (i1[t]:bv[24] / { #x000005 }:bv[24]) "
    "     && o32[t]:bv[24] = (i1[t]:bv[24] / { #x000014 }:bv[24]) ) "
    " : ( o31[t]:bv[24] = { #x000000 }:bv[24]"
    "     && o32[t]:bv[24] = { #x000000 }:bv[24] )"
    ")."
)

HOLD = (
    "always ("
    " ( i7[t]:bv[8] = { #x02 }:bv[8] ) "
    " ? ( o39[t]:bv[24] = i1[t]:bv[24]"
    "     && o30[t]:bv[24] = { #x000000 }:bv[24]"
    "     && o31[t]:bv[24] = { #x000000 }:bv[24] ) "
    " : ( o39[t]:bv[24] = { #x000000 }:bv[24]"
    "     && o30[t]:bv[24] = { #x000000 }:bv[24]"
    "     && o31[t]:bv[24] = { #x000000 }:bv[24] )"
    ")."
)

REFUND = (
    "always ("
    " ( i5[t]:bv[64] >= { #x000000006b359b00 }:bv[64] ) "
    " ? ( o31[t]:bv[24] = i3[t]:bv[24]"
    "     && o38[t]:bv[8] = { #x01 }:bv[8] ) "
    " : ( o31[t]:bv[24] = { #x000000 }:bv[24]"
    "     && o38[t]:bv[8] = { #x00 }:bv[8] )"
    ")."
)

ALLOWANCE = (
    "always ("
    " ( i7[t]:bv[8] = { #x03 }:bv[8]"
    "   && i1[t]:bv[24] <= { #x0001f4 }:bv[24]"
    "   && (i9[t]:bv[24] + i1[t]:bv[24]) <= { #x0001f4 }:bv[24]"
    "   && i5[t]:bv[64] >= { #x000000006b0e0e00 }:bv[64]"
    "   && i5[t]:bv[64] < { #x000000006b359b00 }:bv[64] ) "
    " ? ( o30[t]:bv[24] = i1[t]:bv[24] ) "
    " : ( o30[t]:bv[24] = { #x000000 }:bv[24] )"
    ")."
)

NEXT_DUE = (
    "always ("
    " ( i7[t]:bv[8] = { #x01 }:bv[8] ) "
    " ? ( o41[t]:bv[64] = (i5[t]:bv[64] + { #x0000000000093a80 }:bv[64]) ) "
    " : ( o41[t]:bv[64] = { #x00 }:bv[64] )"
    ")."
)


def _run(tmp_path, name, clause, cases):
    script = tmp_path / f"{name}.py"
    script.write_text(_PREAMBLE + f'''
CLAUSE = {clause!r}
err = apply_rule(CLAUSE)
if "Error" in str(err):
    emit({{"apply_err": str(err)}})
out = {{}}
for case in {json.dumps(cases)}:
    inputs = {{k: v for k, v in case.items() if k != "name"}}
    out[case["name"]] = {{str(k): v for k, v in step(inputs).items()}}
emit({{"apply_err": str(err), "cases": out}})
''')
    env = dict(os.environ)
    env["PROOF_DB"] = str(tmp_path / f"{name}.db")
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env["PYTHONPATH"] = repo_root + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        env=env,
        timeout=180,
    )
    line = next(
        (line for line in proc.stdout.splitlines() if line.startswith(SENTINEL)),
        None,
    )
    assert line is not None, (
        f"proof produced no result (exit={proc.returncode})\\n"
        f"stdout tail: {proc.stdout[-800:]}\\n"
        f"stderr tail: {proc.stderr[-800:]}"
    )
    return json.loads(line[len(SENTINEL):])


def _cases(result):
    assert "apply_err" in result, result
    assert "Error" not in result["apply_err"], result
    return result["cases"]


def test_route_clause_pays_twenty_and_net_eighty_one(tmp_path):
    result = _run(tmp_path, "route", ROUTE, [
        {"name": "101", "1": "101", "7": "2"},
        {"name": "zero", "1": "0", "7": "2"},
        {"name": "small", "1": "4", "7": "2"},
    ])
    cases = _cases(result)
    assert cases["101"].get("30", "0") == "0", result
    assert cases["101"]["31"] == "20", result
    assert 101 - int(cases["101"]["31"]) == 81, result
    assert cases["zero"].get("31", "0") == "0", result
    assert cases["small"]["31"] == "0", result
    assert 4 - int(cases["small"]["31"]) == 4, result


def test_route_and_royalty_clause_pays_twenty_five_seventy_six(tmp_path):
    result = _run(tmp_path, "route_royalty", ROUTE_ROYALTY, [
        {"name": "101", "1": "101", "7": "2"},
        {"name": "zero", "1": "0", "7": "2"},
    ])
    cases = _cases(result)
    assert cases["101"].get("30", "0") == "0", result
    assert cases["101"]["31"] == "20", result
    assert cases["101"]["32"] == "5", result
    assert 101 - int(cases["101"]["31"]) - int(cases["101"]["32"]) == 76, result
    assert cases["zero"].get("31", "0") == "0", result
    assert cases["zero"].get("32", "0") == "0", result


def test_credit_clause_holds_the_whole_amount(tmp_path):
    result = _run(tmp_path, "hold", HOLD, [
        {"name": "5000", "1": "5000", "7": "2"},
        {"name": "execute", "1": "500", "7": "3"},
    ])
    cases = _cases(result)
    assert cases["5000"]["39"] == "5000", result
    assert cases["5000"]["30"] == "0", result
    assert cases["5000"]["31"] == "0", result
    assert cases["execute"]["39"] == "0", result


def test_deadline_clause_refunds_and_closes(tmp_path):
    result = _run(tmp_path, "refund", REFUND, [
        {"name": "before", "3": "3800", "5": str(DEADLINE - 1)},
        {"name": "at", "3": "3800", "5": str(DEADLINE)},
        {"name": "after", "3": "3800", "5": str(DEADLINE + 86400)},
    ])
    cases = _cases(result)
    assert cases["before"]["31"] == "0", result
    assert cases["before"]["38"] == "0", result
    assert cases["at"]["31"] == "3800", result
    assert cases["at"]["38"] == "1", result
    assert cases["after"]["31"] == "3800", result
    assert cases["after"]["38"] == "1", result


def test_allowance_clause_pays_once_under_five_hundred(tmp_path):
    result = _run(tmp_path, "allowance", ALLOWANCE, [
        {"name": "first", "1": "500", "7": "3", "9": "0", "5": str(START)},
        {"name": "second", "1": "500", "7": "3", "9": "500", "5": str(START)},
        {"name": "over", "1": "501", "7": "3", "9": "0", "5": str(START)},
        {"name": "early", "1": "500", "7": "3", "9": "0", "5": str(START - 1)},
        {"name": "after", "1": "500", "7": "3", "9": "0", "5": str(DEADLINE)},
    ])
    cases = _cases(result)
    assert cases["first"]["30"] == "500", result
    assert cases["second"]["30"] == "0", result
    assert cases["over"]["30"] == "0", result
    assert cases["early"]["30"] == "0", result
    assert cases["after"]["30"] == "0", result


def test_due_clause_schedules_the_next_period(tmp_path):
    result = _run(tmp_path, "next_due", NEXT_DUE, [
        {"name": "due", "5": str(START), "7": "1"},
        {"name": "execute", "5": str(START), "7": "3"},
    ])
    cases = _cases(result)
    assert cases["due"]["41"] == str(START + WEEK), result
    assert cases["execute"]["41"] == "0", result
