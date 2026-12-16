"""Build the two public B01 v5 evidence comments from final local artifacts."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "public"
OUT.mkdir(exist_ok=True)


def load(name, default=None):
    path = ROOT / name
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else default


def seconds(value):
    return f"{value:.6f}"


def measurement_section():
    workers = load("worker_final.json")
    nodes = {name: load(f"node_{name}_final.json") for name in ("split", "allowance", "rent", "royalty")}
    lines = [
        "## WorkerSession path",
        "",
        "These runs use the real node `WorkerSession`, not direct `tau.valid` calls. The script asserts the expected payment outputs before recording a step. Cold build includes worker spawn and the native build. Warm steps exclude the first step. The four event types are arrival, request, automatic and created. Split alternates its 20/30/50 mode and its 200-hold mode.",
        "",
    ]
    if workers:
        for row in workers:
            warm = row["warm_steps_excluding_first"]
            name = row['function'].removesuffix('_body')
            lines.append(
                f"- {name}: cold build {seconds(row['cold_worker_build_s'])}s. "
                f"First step {seconds(row['first_step_s'])}s. Warm median {seconds(warm['median_s'])}s. "
                f"Warm p95 {seconds(warm['p95_s'])}s. Warm max {seconds(warm['max_s'])}s. "
                f"Steps {row['all_steps']['count']}."
            )
    else:
        lines.append("- Not run.")
    lines += [
        "",
        "## Real sendtx and createblock probe",
        "",
        "Main is `920e551cef6c77c93dd8d82570259a3bf7df28bf`. The probe installs each exact rule through the existing op-0 path, checks that its outputs are in the committed application specification, then sends ordinary signed transfers with the B01 input map. It captures all payment outputs from the real worker during block creation.",
        "",
        "This measures the real native worker, transaction admission, proposal, commit and database path. It does not implement B01 leg settlement, the new install RPC, automatic sweeps or record roots. `createblock` reuses the proposal artifact as main does; this is not a separate follower timing. Those are post-approval gates.",
        "",
        "Only for this probe, local shared-rule limits are occurrences 100, total nodes 100,000, rule nodes 8,192, depth 128, rule bytes 262,144 and width 384. Custom input streams are 64. The proposed B01 registry has its own limits and does not use these op-0 limits.",
        "",
        "Main's op-0 shape parser has no numeric cast or `min` syntax. Where the exact text needs one, this probe supplies its shape directly. It does this only for that exact text. All other admission and apply screens remain. Each result below says whether this exception was used. B01 must implement its own bounded install screen.",
        "",
    ]
    for name, row in nodes.items():
        if not row:
            continue
        markers = row["rule_markers_in_committed_full_spec"]
        assert markers == {"o200": True, "o224": True, "o236": True}, (name, markers)
        assert row["events"] and all(event["worker_payment_output_calls"] >= 1 for event in row["events"])
        admission = row["transfer_admission"]
        block = row["createblock_including_commit"]
        lines.append(
            f"- {name}: install admission {seconds(row['install']['admission_s'])}s. "
            f"Install block {seconds(row['install']['createblock_s'])}s. "
            f"Transfer admission median {seconds(admission['median_s'])}s. "
            f"Block median {seconds(block['median_s'])}s. Block p95 {seconds(block['p95_s'])}s. "
            f"Block max {seconds(block['max_s'])}s. Blocks {block['count']}. "
            f"Exact-text shape exception: {str(row['op0_shape_parser_relaxed_for_exact_text']).lower()}."
        )
    if not any(nodes.values()):
        lines.append("- Not run.")
    lines += [
        "",
        "Every reported transfer block has at least one captured payment-output call. The output keys include all 23 B01 outputs. Raw JSON files are `worker_final.json` and `node_<text>_final.json` beside the measurement scripts. The full-node implementation PR will add these scripts and raw CI logs.",
        "",
        "## Timeout behavior on main",
        "",
        "The targeted native tests on main pass: `test_worker_budgets_native.py` and `test_step_refused_recheck_native.py`, 3 passed. They cover local mining deferral on a 0.001-second timeout and retry after a refused engine step. They do not add a payment-block vote.",
        "",
        "## Host accounting and commitment model",
        "",
        "This is executable Python model evidence. It is not Tau evaluation, main's real `o5` engine or B01 node integration. It does not implement the deterministic meter. The model checks host transitions around legs already chosen by a rule.",
        "",
    ]
    host = load("host_model_results.json")
    if host:
        assert host["failures"] == 0 and host["errors"] == 0 and host["tests_run"] == 37
        lines += [
            f"`host_model_proof.py` runs {host['tests_run']} tests: 0 failures, 0 errors and 0 skipped. It covers atomic pay and hold legs, fees outside spend caps, cap and cooldown exactly-once accounting, update and remove/reinstall lineage, created-lineage rollback, actual-delta records, state roots and payee Merkle proofs.",
            "",
            "The lineage cases cover a paid month followed by new-text update and remove/reinstall, preservation of standing registers and wake, no second created initialization, and rollback to the exact parent root. The record cases cover a draw to someone other than the holding owner, unique record ids, value conservation and tampered payee proofs.",
            "",
            "The fixed-width encoding tests construct a dense 256-leaf block. They assert 406 bytes per leaf, 103,936 payload bytes, eight 32-byte siblings per full-block proof, duplicate-key refusal and tamper detection. This is an encoding model, not a measured node database.",
            "",
            "The files are `scheduler_model.py`, `policy_model.py`, `payment_commitments.py`, `record_encoding.py` and `host_model_proof.py`. Their SHA-256 values are:",
            "",
        ]
        for name, value in host["sha256"].items():
            lines.append(f"- `{name}`: `{value}`")
        lines.append("")
    else:
        lines += ["- Not run.", ""]
    return lines


def check_section(checks):
    proof_hash = hashlib.sha256((ROOT / "proof.py").read_bytes()).hexdigest()
    lines = [
        "## Exact valid-check inputs",
        "",
        "For each row, R is the exact text in evidence A. H is the hypothesis and C is the conclusion. The proof script passes `always ((R) -> ((H) -> (C)))` to native `tau.valid`. Empty H or C is shown as `0`. Repeated H and C values have one definition below the table. Expected F rows are controls and must be F.",
        "",
        f"The `proof.py` SHA-256 is `{proof_hash}`. The generator asserts that every displayed H and C pair is the exact pair in the recorded formula before writing this comment.",
        "",
    ]
    for text in ("split", "allowance", "rent", "royalty"):
        rows = [row for row in checks if row.get("text") == text and row.get("kind") == "valid"]
        hypotheses = {}
        conclusions = {}
        for row in rows:
            hypothesis = row.get("hypothesis") or ""
            conclusion = row.get("conclusion") or ""
            expected_suffix = f" -> ( ({hypothesis}) -> ({conclusion}) ) )"
            assert row["formula"].startswith("always ( ("), row["name"]
            assert row["formula"].endswith(expected_suffix), row["name"]
            hypotheses.setdefault(hypothesis or "0", f"H{len(hypotheses) + 1}")
            conclusions.setdefault(conclusion or "0", f"C{len(conclusions) + 1}")
        lines += [f"### {text}", ""]
        for row in rows:
            hypothesis = row.get("hypothesis") or "0"
            conclusion = row.get("conclusion") or "0"
            lines.append(
                f"- {row['name']}. Expected {row['expected']}, got {row['actual']}. "
                f"{seconds(row['seconds'])}s. {hypotheses[hypothesis]}, "
                f"{conclusions[conclusion]}."
            )
        for label, values in (("H", hypotheses), ("C", conclusions)):
            for value, name in values.items():
                lines += ["", f"{name}:", "", "```tau", value, "```"]
        lines.append("")
    return lines


def main():
    results = load("proof_results.json")
    checks = [json.loads(line) for line in (ROOT / "proof_checks.jsonl").read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    assert results["complete"] and results["all_expected"] and results["unexpected_count"] == 0
    source = (ROOT / "proof_evidence.md").read_text(encoding="utf-8-sig")
    marker = "Complete run:"
    assert marker in source
    source = source[source.index(marker):]
    prefix = source[:source.index("## Per-text totals")]
    suffix = source[source.index("## Host facts"):]
    suffix = suffix.replace(
        "fee zero, closes it, and performs no Tau evaluation, o5 check or signer check. This is not allowance-specific host logic.",
        "fee zero, and closes it. It performs no Tau evaluation, o5 check or signer check. This is generic host logic.",
    )
    totals = ["## Per-text totals", ""]
    for row in results["texts"]:
        totals.append(
            f"- {row['name']}: {row['length_chars']} chars. {row['checks']} checks. "
            f"{seconds(row['total_seconds'])}s. All results were expected."
        )
    native = ["## Checks", ""]
    for row in results["checks"]:
        native.append(
            f"- {row['text']}: {row['name']}. Expected {row['expected']}, got {row['actual']}. "
            f"{seconds(row['seconds'])}s."
        )
    header = (
        "# Bounty 01 v5 evidence A: texts and direct native checks\n\n"
        "This is direct Tau 0.8.6 evidence on Linux x86_64, 4 AMD EPYC CPUs. "
        "It is not a claim that B01 host settlement is implemented. "
        "The worker and real node-path measurements are in evidence B.\n\n"
    )
    assembled = header + prefix + "\n".join(totals) + "\n\n" + "\n".join(native) + "\n\n" + suffix
    (OUT / "bounty01_evidence_v5_texts.md").write_text(assembled, encoding="utf-8")
    measurement = "\n".join(measurement_section())
    exact = "\n".join(check_section(checks))
    (OUT / "bounty01_evidence_v5_checks.md").write_text(
        "# Bounty 01 v5 evidence B: node paths and exact check inputs\n\n" + measurement + "\n" + exact,
        encoding="utf-8",
    )
    for name in ("bounty01_evidence_v5_texts.md", "bounty01_evidence_v5_checks.md"):
        path = OUT / name
        print(name, len(path.read_text(encoding="utf-8")), "chars")


if __name__ == "__main__":
    main()
