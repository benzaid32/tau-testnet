"""Build the two public B01 v5 evidence comments from final local artifacts."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT.parent


def load(name, default=None):
    path = ROOT / name
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else default


def seconds(value):
    return f"{value:.6f}"


def measurement_section():
    workers = load("worker_final.json")
    nodes = {name: load(f"node_{name}_final.json") for name in ("split", "allowance", "rent", "royalty")}
    lines = [
        "## Public reproduction run",
        "",
        "The [public CI run](https://github.com/benzaid32/tau-b01-ci/actions/runs/49904892867) passed all four jobs on mirror commit `cd7ecd00c1625f760821ca1d40bf776bfb1c41cc`. Host-model and settlement-artifact jobs passed on Ubuntu and Windows. The native-proof job passed on Linux with the official Tau 0.8.6 wheel pinned by SHA-256.",
        "",
        "Fresh CI results: the original proof has 53 expected results and 0 unexpected in 146.289294s. Escrow has 12 checks and 0 unexpected in 29.861701s. Output uniqueness has 3 checks and 0 unexpected in 1.672488s. The clean stress run has 85 fresh calls: 83 completed with 74 T and 9 expected F, and 2 timeouts have no semantic verdict. There are 0 mismatches.",
        "",
        "The run validates the recorded settlement artifacts with 8 tests but does not rerun its five native scenarios. It does not rerun the independent follower probe or the supplemental universal royalty query. Those remain separately recorded local Windows evidence. CI artifacts are attached to the run.",
        "",
        "## WorkerSession path",
        "",
        "These runs use the real node `WorkerSession`, not direct `tau.valid` calls. The script asserts the expected payment outputs before recording a step. Cold build includes worker spawn and the native build. Warm steps exclude the first step. The four event types are arrival, request, automatic and created. Split alternates its 20/30/50 mode and its 200-hold mode.",
        "",
        "Scripts and raw artifacts are public on the [B01 v5 evidence branch](https://github.com/benzaid32/tau-testnet/tree/bounty-01-v5-evidence/evidence/b01_v5). This is not a code PR.",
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
        assert host["failures"] == 0 and host["errors"] == 0 and host["tests_run"] == 38
        lines += [
            f"`host_model_proof.py` runs {host['tests_run']} tests: 0 failures, 0 errors and 0 skipped. It covers atomic pay and hold legs, fees outside spend caps, cap and cooldown exactly-once accounting, update and remove/reinstall lineage, created-lineage rollback, actual-delta records, state roots and payee Merkle proofs.",
            "",
            "The lineage cases cover a paid month followed by new-text update and remove/reinstall, preservation of standing registers and wake, no second created initialization, and rollback to the exact parent root. The record cases cover a draw to someone other than the holding owner, unique record ids, value conservation and tampered payee proofs.",
            "",
            "The fixed-width encoding tests construct a dense 256-leaf block. They assert 406 bytes per leaf, 103,936 payload bytes, eight 32-byte siblings per full-block proof, duplicate-key refusal and tamper detection. This is an encoding model, not a measured node database.",
            "",
            "One deterministic property test covers 10,000 gross, basis-point and fee combinations. Every split conserves value and every canonical actual-delta record sums to zero. This is Python host arithmetic, not a replacement for the native Tau royalty checks.",
            "",
            "The files are `scheduler_model.py`, `policy_model.py`, `payment_commitments.py`, `record_encoding.py` and `host_model_proof.py`. Their SHA-256 values are:",
            "",
        ]
        for name, value in host["sha256"].items():
            lines.append(f"- `{name}`: `{value}`")
        lines.append("")
    else:
        lines += ["- Not run.", ""]
    rounding = load("rounding_results.json")
    if rounding:
        assert rounding["checks"] == 4 and rounding["unexpected_count"] == 0
        lines += [
            "## Supplemental native royalty rounding",
            "",
            f"These four new direct Tau 0.8.6 checks ran on {rounding['platform']} with tau-nanobind {rounding['tau_nanobind']}. They are separate from the original 53-check Linux package. They do not change its texts, script hash or timings. Total new engine time: {seconds(rounding['total_seconds'])}s.",
            "",
        ]
        for row in rounding["results"]:
            lines.append(
                f"- {row['name']}. Expected {row['expected']}, got {row['actual']}. {seconds(row['seconds'])}s."
            )
        lines += [
            "",
            "The universal check proves the quotient lower and upper bounds, not only `share <= gross`. The exact maximum case is gross 16,777,215 at 9,999 basis points: share 16,775,537 and remainder 1,678. The one-unit case has no leg. The off-by-one control is expected F.",
            "",
            f"`rounding_proof.py` SHA-256: `{rounding['proof_sha256']}`. Exact formulas and reports are in `rounding_results.json`. This remains direct native evidence, not host settlement or meter evidence.",
            "",
        ]
    escrow = load("escrow_results.json")
    if escrow:
        assert escrow["checks"] == 12 and escrow["unexpected_count"] == 0
        lines += [
            "## Native two-of-three work escrow",
            "",
            f"This is an original fifth Tau text for #63. It ran on {escrow['platform']} with tau-nanobind {escrow['tau_nanobind']}. The exact text is {escrow['text_length']} characters with SHA-256 `{escrow['text_sha256']}`. {escrow['checks']} direct native checks took {seconds(escrow['total_seconds'])}s together.",
            "",
            "Parties 0, 1 and 2 are reviewers. Party 3 is the worker. The first distinct reviewer records one bit. The second distinct reviewer closes the holding with four legs: worker pay, defect pay, warranty hold and remainder to the owner. The paid marker and holding close stop another settlement. A duplicate reviewer, wrong signer or short balance cannot pay.",
            "",
        ]
        for row in escrow["results"]:
            lines.append(
                f"- {row['name']}. Expected {row['expected']}, got {row['actual']}. {seconds(row['seconds'])}s."
            )
        lines += [
            "",
            f"`escrow_proof.py` SHA-256: `{escrow['proof_sha256']}`. The exact text is in `escrow_text.md`; formulas and reports are in `escrow_results.json`. This is direct native rule evidence. It is not a claim that escrow host settlement is already integrated.",
            "",
        ]
    uniqueness = load("uniqueness_results.json")
    if uniqueness:
        assert uniqueness["checks"] == 3 and uniqueness["unexpected_count"] == 0
        lines += [
            "## Native output-uniqueness construction",
            "",
            "The installer duplicates the rule with fresh proof-only output names and the same inputs, then requires all 23 output pairs to be equal. This is a mandatory install query in the design, not an assumption from `realizable` or from writing every output.",
            "",
        ]
        for row in uniqueness["results"]:
            lines.append(
                f"- {row['name']}. Expected {row['expected']}, got {row['actual']}. {seconds(row['seconds'])}s."
            )
        lines += [
            "",
            f"Total: {seconds(uniqueness['total_seconds'])}s on Tau 0.8.6. `uniqueness_proof.py` SHA-256: `{uniqueness['proof_sha256']}`. The exact split text passes. The realizable ambiguous control fails uniqueness as expected. Formulas and reports are in `uniqueness_results.json`. This proves the construction and one reference text; every other installation still needs its own query.",
            "",
        ]
    stress_path = ROOT / "stress" / "stress_results.jsonl"
    if stress_path.exists():
        stress_rows = [json.loads(line) for line in stress_path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
        direct = [row for row in stress_rows if row["run_id"] == "direct-cold"]
        completed = [row for row in direct if row["status"] == "completed"]
        timeouts = [row for row in direct if row["timeout"]]
        assert len(direct) == 85 and len(completed) == 75 and len(timeouts) == 10
        assert all(row["result"] == row["expected"] for row in completed)
        assert all(row["no_semantic_verdict"] and row["result"] is None for row in timeouts)
        slowest = max(completed, key=lambda row: row["native_elapsed_seconds"])
        history = [row for row in stress_rows if row["run_id"] == "same-process-history"]
        assert len(history) == 6
        lines += [
            "## Original adversarial Tau corpus",
            "",
            "The corpus has 16 original texts and 69 validity queries. It covers arithmetic-heavy expressions, DNF guards, deep nesting, four-leg fan-out, a 12-query case and reference-text mutations. No competitor text was copied.",
            "",
            f"Of 85 fresh-process calls, 75 completed: 66 T and 9 expected-F controls, with 0 mismatches. Ten crossed the 25-second local censor and have no semantic verdict. The slowest completed call was `{slowest['case_id']}` / `{slowest['operation']}` at {seconds(slowest['native_elapsed_seconds'])}s. Direct isolated-operation wall time summed to 618.731s.",
            "",
            "Six exact operations also ran three times in one process. Their results stayed unchanged while timings varied. These are cache-history observations only; the binding internals were not audited and no cache cause is claimed. `tref_count()` is recorded as an observation, not as a work meter.",
            "",
            "Six WorkerSession spawn attempts failed before evaluation on main's existing Windows `pass_fds` assertion. This corpus therefore adds no worker cold/warm timing. It does not prove bounded seconds, a deterministic meter or cross-platform equivalence. The full per-call table, exact commands, formulas, hashes and timeout labels are in `stress/stress_report.md` and `stress/stress_results.jsonl`.",
            "",
        ]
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
    follower = load("follower/follower_results.json")
    if follower:
        assert follower["status"] == "passed" and len(follower["checks"]) == 14 and not follower["errors"]
        lines += [
            "## Independent current-node follower",
            "",
            f"Fourteen checks passed with 0 errors in {seconds(follower['elapsed_s'])}s on Tau 0.8.6. The base is `2cd0188`, the B02 view branch rebased on main `920e551`; it does not contain B01 settlement.",
            "",
        ]
        for name in follower["checks"]:
            lines.append(f"- {name}.")
        lines += [
            "",
            "Each block crosses the boundary as canonical JSON. The follower uses a new process and SQLite database, `Block.from_dict` and `process_new_block`. Every observed follower commit-artifact claim returned `artifact_present: false`. Restart and full replay match. The one-block-longer side branch wins and its replayed worker outputs match.",
            "",
            "The probe uses a disclosed Windows loopback worker-result transport because main's `pass_fds` transport is unavailable there. Zero-only sequence entries are normalized; nonzero sequences and all compared consensus hashes remain exact. Split uses default 60-second budgets. Allowance uses disclosed 180-second admission, communication and mining budgets after the default install timed out. These are local timeouts, not verdicts.",
            "",
            "This proves the tested current op-0 path only. It is not B01 settlement, automatic sweeps or payment-record roots. Both sides run the same repository version. Full logs and serialized-block hashes are in `follower/follower_report.md` and `follower/follower_results.json`.",
            "",
        ]
    settlement = load("settlement_prototype/settlement_results.json")
    if settlement:
        assert settlement["status"] == "passed" and len(settlement["scenarios"]) == 5
        assert all(case["passed"] for case in settlement["scenarios"].values())
        lines += [
            "## Disclosed-hook settlement prototype",
            "",
            f"Five native scenarios passed in {seconds(settlement['elapsed_s'])}s. The saved-artifact suite also passed 8 tests. This prototype uses real signed transactions, `sendtx`, `createblock`, real WorkerSession outputs and real balance overlays on base `920e551`. Probe SHA-256: `{settlement['script_sha256']}`.",
            "",
            "- Split: 100 becomes 20, 30 and 50 with one fee. An independent follower matches state, events and outputs without a proposer commit artifact.",
            "- Composition: 1,000 becomes 800 free credit and a 200 holding. Three 50 draws leave 50. An empty due block returns 50 without Tau, a signature or a fee. An independent follower matches all five blocks.",
            "- Two payers: two independent 200 holdings return to their own original payers, not one shared refund account.",
            "- Invalid arrival self-route: no transaction, balance, holding, sequence use or fee survives.",
            "- Invalid created terminal fields: the parent arrival and created step roll back together.",
            "",
            "This is not production B01 integration. The output bridge and sweep use narrow local hooks. Rules are static out-of-band fixtures. Holding metadata is in memory on lifecycle copies and principal uses synthetic balance accounts. Main's state root does not commit that metadata. Worker preflight order is not final production order. Only one hooked signed transaction is allowed per block.",
            "",
            "There is no production install path, durable payment schema or state root, current `o5` integration, deterministic meter, admission preview, queue limit, new RPC type, restart, snapshot or fork test. Split and composition have independent followers; the other three scenarios are proposer-only. The complete hooks and nonclaims are in `settlement_prototype/settlement_report.md`; raw blocks, outputs, balances and events are in `settlement_results.json`.",
            "",
        ]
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
    escrow = load("escrow_results.json")
    if escrow and escrow["checks"] == 12 and escrow["unexpected_count"] == 0:
        escrow_text = (ROOT / "escrow_text.md").read_text(encoding="utf-8-sig")
        assembled += "\n\n" + escrow_text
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
