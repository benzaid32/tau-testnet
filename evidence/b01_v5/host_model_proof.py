"""Run the B01 host-model evidence and write its exact result bundle."""

import hashlib
import json
import platform
import unittest
from datetime import datetime, timezone
from pathlib import Path

import payment_commitments
import policy_model
import record_encoding
import scheduler_model


ROOT = Path(__file__).resolve().parent
MODULES = (scheduler_model, policy_model, payment_commitments, record_encoding)
FILES = (
    "scheduler_model.py",
    "policy_model.py",
    "payment_commitments.py",
    "record_encoding.py",
    "host_model_proof.py",
)


def main():
    suite = unittest.TestSuite()
    for module in MODULES:
        suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(module))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    report = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "tests_run": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "skipped": len(result.skipped),
        "scope": [
            "atomic pay and hold legs",
            "cap and cooldown exactly-once host accounting",
            "fees outside spend caps",
            "update and remove/reinstall lineage preservation",
            "holding and created-lineage rollback",
            "canonical actual-delta payment records",
            "payment state roots and payee Merkle proofs",
            "fixed-width record encoding and dense-block proof bounds",
        ],
        "not_evidence_of": [
            "Tau evaluation",
            "main's real o5 policy engine",
            "B01 node integration or automatic sweep implementation",
            "a deterministic tau-lang meter",
        ],
        "sha256": {
            name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
            for name in FILES
        },
    }
    (ROOT / "host_model_results.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
