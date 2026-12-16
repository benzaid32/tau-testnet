"""Measure B01 rule steps through the node's real WorkerSession.

Run inside a tau-testnet checkout with the official native tau binding installed.
This measures the worker/evaluator path, not an unimplemented B01 RPC handler.
"""

import argparse
import importlib.util
import json
import os
import pathlib
import platform
import statistics
import time

import tau
import tau_session

REPO = pathlib.Path(__file__).resolve().parent / "repo"
if not REPO.exists():
    REPO = pathlib.Path(os.environ["TAU_REPO"])
ZERO = "0"
ADDR = {name: "{ #x" + (f"{n:02x}" * 48) + " }:bv[384]" for name, n in {
    "owner": 1,
    "payer": 2,
    "beneficiary": 3,
    "party0": 4,
    "party1": 5,
    "party2": 6,
    "party3": 7,
    "recipient": 8,
}.items()}


def load_body(module_path, function):
    spec = importlib.util.spec_from_file_location("measured_rules", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return getattr(module, function)()


def inputs(event, changes=None):
    values = {
        2: "200",
        5: "1000",
        200: str(event),
        201: "50",
        202: ZERO,
        203: ZERO,
        204: ADDR["owner"],
        205: ADDR["beneficiary"],
        206: ADDR["payer"],
        207: "1000",
        210: "4",
        211: "0",
        214: "0",
        216: "0",
        218: "50",
        219: "0",
        220: "100000",
        221: "604800",
        222: ADDR["party0"],
        223: ADDR["party1"],
        224: ADDR["party2"],
        225: ADDR["party3"],
        226: "2029000",
        227: "16",
        228: "31",
        229: "1767225600",
        230: "1769904000",
        231: "31",
        232: "200000",
        234: ADDR["owner"],
        236: "100000",
    }
    if event == 2:
        values[202] = ADDR["party0"]
        values[203] = ADDR["recipient"]
    values.update(changes or {})
    return values


def summary(samples):
    ordered = sorted(samples)
    return {
        "count": len(samples),
        "median_s": statistics.median(samples),
        "p95_s": ordered[max(0, (95 * len(ordered) + 99) // 100 - 1)],
        "max_s": max(samples),
        "samples_s": samples,
    }


def measure(module_path, function, repeat):
    body = load_body(module_path, function)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    started = time.perf_counter()
    session = tau_session.WorkerSession.spawn(
        f"always ( {body} ).", cwd=str(REPO), env=env,
    )
    cold_build = time.perf_counter() - started
    samples = []
    records = []
    try:
        events = [1, 2, 3, 4]
        for index in range(repeat):
            event = events[index % len(events)]
            changes = {5: "200000"} if event == 3 else {}
            if function == "split_body" and event == 1:
                composition = (index // 4) % 2 == 1
                changes.update({201: "1000" if composition else "100", 211: "1" if composition else "0"})
            if function == "royalty_body" and event == 1:
                changes.update({201: "101", 210: "2000"})
            if function == "rent_body" and event in (3, 4):
                changes.update({
                    5: "1767300000", 207: "1767225600", 220: "1767225600",
                    226: "24312", 227: "2", 228: "31", 229: "1767225600",
                    230: "1769904000", 231: "31", 236: "1767225600",
                })
                if event == 4:
                    changes.update({207: "1767300000", 220: "1767384000"})
            before = time.perf_counter()
            out = session.evaluate(
                inputs(event, changes), multi=True, record=False,
                source=f"b01-{function}-{event}",
            )
            elapsed = time.perf_counter() - before
            def number(stream):
                value = out[stream]
                if isinstance(value, int):
                    return value
                text = str(value)
                if text.isdigit():
                    return int(text)
                return int(text.split("{", 1)[1].split("}", 1)[0].strip())
            if function == "split_body" and event == 1:
                if changes[211] == "0":
                    assert (number(200), number(204), number(208)) == (20, 30, 50)
                else:
                    assert (number(200), number(202), number(203)) == (200, 2, 4)
            if function == "allowance_body" and event == 2:
                assert number(200) == 50
            if function == "allowance_body" and event == 4:
                assert number(236) == 101000
            if function == "rent_body" and event == 3:
                assert number(200) == 50
            if function == "royalty_body" and event == 1:
                assert number(200) == 20
            samples.append(elapsed)
            records.append({"event": event, "seconds": elapsed, "outputs": {str(k): str(v) for k, v in out.items()}})
    finally:
        session.dispose()
    return {
        "function": function,
        "text_chars": len(body),
        "cold_worker_build_s": cold_build,
        "first_step_s": samples[0],
        "warm_steps_excluding_first": summary(samples[1:]),
        "all_steps": summary(samples),
        "records": records,
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "processor": platform.processor(),
            "cpu_count": os.cpu_count(),
            "tau_module": str(tau.__file__),
            "node_repo": str(REPO),
        },
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("module")
    parser.add_argument("functions", nargs="+")
    parser.add_argument("--repeat", type=int, default=13)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    results = [measure(pathlib.Path(args.module).resolve(), name, args.repeat) for name in args.functions]
    pathlib.Path(args.out).write_text(json.dumps(results, indent=2), encoding="utf-8")
    for result in results:
        print(json.dumps({k: v for k, v in result.items() if k != "records"}, indent=2))


if __name__ == "__main__":
    main()
