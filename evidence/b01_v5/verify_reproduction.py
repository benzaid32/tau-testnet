"""Compare a fresh native proof with the recorded semantic artifacts."""

import argparse
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def load_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--prefix", default="ci_proof_")
    args = parser.parse_args()
    recorded = load_json(ROOT / "proof_results.json")
    fresh = load_json(ROOT / f"{args.prefix}results.json")
    assert fresh["complete"] and fresh["all_expected"] and fresh["unexpected_count"] == 0
    for key in ("check_count", "realizable_count", "valid_count", "expected_false_control_count"):
        assert fresh[key] == recorded[key], (key, fresh[key], recorded[key])
    summary_keys = ("kind", "text", "name", "expected", "actual")
    recorded_summary = [{key: row[key] for key in summary_keys} for row in recorded["checks"]]
    fresh_summary = [{key: row[key] for key in summary_keys} for row in fresh["checks"]]
    assert fresh_summary == recorded_summary
    assert [row["sha256"] for row in fresh["texts"]] == [row["sha256"] for row in recorded["texts"]]
    recorded_checks = load_jsonl(ROOT / "proof_checks.jsonl")
    fresh_checks = load_jsonl(ROOT / f"{args.prefix}checks.jsonl")
    assert len(fresh_checks) == len(recorded_checks) == 53
    for index, (new, old) in enumerate(zip(fresh_checks, recorded_checks)):
        assert new["formula"] == old["formula"], (index, new["name"])
        assert new["hypothesis"] == old["hypothesis"], (index, new["name"])
        assert new["conclusion"] == old["conclusion"], (index, new["name"])
        assert new["actual"] == new["expected"] == old["expected"], (index, new["name"])
    print("Native reproduction passed: 53 exact formulas and expected results, four exact text hashes.")


if __name__ == "__main__":
    main()
