"""Export verified source-only outcomes from the complete local Gemma matrix."""

import csv
from collections import defaultdict
import json
from statistics import mean

from run_local_gemma_matrix import (
    LOCAL_MODEL, OUTPUT, PIPELINE, PROTOCOL, design, read, repair_only, run_name, runner,
)
from review.study_statistics import holm, paired, repeated_cluster_ci, wilson


COMPARISONS = (
    ("A", "B"), ("A", "no_guidance"), ("A", "no_examples"),
    ("A", "C"), ("A", "simple"), ("A_strict", "A"),
)


def csv_table(path, rows):
    fields = list(rows[0])
    temporary = path.with_suffix(".csv.tmp")
    with temporary.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({
                key: json.dumps(value, sort_keys=True) if isinstance(value, (dict, list)) else value
                for key, value in row.items()
            })
    temporary.replace(path)


def verified_runs():
    runs = {}
    for cell in design():
        directory = OUTPUT / run_name(cell)
        report = read(directory / "repair-only-report.json")
        manifest = read(directory / "manifest.json")
        if report.get("status") != "complete" or manifest.get("status") != "complete":
            raise ValueError(f"Complete evidence is missing for {directory.name}")
        if any(report.get(key) != value for key, value in {
            "protocol_id": PROTOCOL, "provider": "local", "model": LOCAL_MODEL,
            "validation_mode": "source_only",
            **{key: cell[key] for key in ("dataset", "condition", "repetition")},
        }.items()):
            raise ValueError(f"Run identity differs from the declared plan: {directory.name}")
        if manifest.get("serving_profile") != report.get("serving_profile"):
            raise ValueError(f"Serving profile mismatch: {directory.name}")
        repair_only.assert_safe(report)
        outcomes = report["finding_outcomes"]
        if len(outcomes) != manifest["eligible_findings"] or len(outcomes) != report["sast"]["baseline_findings"]:
            raise ValueError(f"Finding coverage mismatch: {directory.name}")
        if len({row["finding"] for row in outcomes}) != len(outcomes):
            raise ValueError(f"Duplicate findings: {directory.name}")
        if any(row["joint_security"] is not None or row["runtime_test_change"] is not None
               or row["behavioral_assertions_pass"] is not None for row in outcomes):
            raise ValueError(f"Unexpected runtime measurement in source-only evidence: {directory.name}")
        scan = directory / "post-sast" / "scan.sarif"
        provenance = read(scan.with_name("scan-provenance.json"))
        if runner.digest(scan) != provenance.get("sarif_sha256"):
            raise ValueError(f"CodeQL evidence hash mismatch: {directory.name}")
        runs[(cell["dataset"], cell["condition"], cell["repetition"])] = report
    if len(runs) != 84:
        raise ValueError("Expected 84 completed experimental cells")
    if len({json.dumps(report["serving_profile"], sort_keys=True) for report in runs.values()}) != 1:
        raise ValueError("The completed matrix contains multiple serving profiles")
    return runs


def main():
    runs = verified_runs()
    directory = OUTPUT / "analysis"
    directory.mkdir(exist_ok=True)
    findings, configurations, per_run, effects, factorial, repeated = [], [], [], [], [], []
    groups, cwe_counts = defaultdict(list), defaultdict(lambda: dict(findings=0, accepted=0, known_resolved=0, ambiguous=0))
    library = read(PIPELINE / "llm/guidance_library.review-2.json")
    supported = {entry["cwe"] for entry in library["entries"]}

    for (dataset, condition, repetition), report in sorted(runs.items()):
        identity = dict(model=LOCAL_MODEL, dataset=dataset, condition=condition, repetition=repetition)
        sast = report["sast"]
        per_run.append({
            **identity, "baseline_alerts": sast["baseline_findings"], "resolved_alerts": sast["resolved_findings"],
            "new_alerts": sast["new_findings"], "accepted_patches": report["accepted_patches"],
            "resolution_rate": sast["resolution_rate"],
            "resolution_wilson_ci95": wilson(sast["resolved_findings"], sast["baseline_findings"]),
            "wall_seconds": report["wall_seconds"], "codeql_seconds": report["scan_seconds"],
        })
        configurations.append({
            **identity, **{key: report.get(key) for key in (
                "protocol_id", "provider", "source_commit", "sarif_sha256", "library_version",
                "library_sha256", "max_tokens", "temperature", "context_profile", "validation_mode",
                "test_policy_sha256", "minimality_policy", "validation_settings",
                "implementation_sha256", "serving_profile",
            )},
        })
        groups[(dataset, condition)].append(report)
        for row in report["finding_outcomes"]:
            findings.append({**identity, **{key: row.get(key) for key in (
                "finding", "cwe", "accepted", "resolved", "resolution_identity", "attempts",
                "static_check_change", "runtime_test_change", "behavioral_assertions_pass", "joint_security",
            )}})
            count = cwe_counts[(dataset, condition, row["cwe"] or "unknown")]
            count["findings"] += 1
            count["accepted"] += row["accepted"] is True
            count["known_resolved"] += row["resolved"] is True
            count["ambiguous"] += row["resolved"] is None

    conditions = []
    for (dataset, condition), group in sorted(groups.items()):
        rates = [row["sast"]["resolution_rate"] for row in group]
        conditions.append(dict(
            model=LOCAL_MODEL, dataset=dataset, condition=condition, repetitions=len(group),
            baseline_alerts=sum(row["sast"]["baseline_findings"] for row in group),
            resolved_alerts=sum(row["sast"]["resolved_findings"] for row in group),
            new_alerts=sum(row["sast"]["new_findings"] for row in group),
            mean_resolution_rate=mean(rates), repetition_cluster_ci95=repeated_cluster_ci(rates),
            accepted_patches=sum(row["accepted_patches"] for row in group),
        ))

    for dataset in repair_only.DATASETS:
        for repetition in (1, 2, 3):
            cells = {condition: runs[(dataset, condition, repetition)] for condition in runner.CONDITIONS}
            covered = sum(row["cwe"] in supported for row in cells["A"]["finding_outcomes"])
            rates = {condition: report["sast"]["resolution_rate"] for condition, report in cells.items()}
            factorial.append(dict(
                dataset=dataset, repetition=repetition, guidance_covered_findings=covered,
                guidance_main_effect_pp=50*((rates["A"]-rates["no_guidance"])+(rates["no_examples"]-rates["B"])) if covered else None,
                examples_main_effect_pp=50*((rates["A"]-rates["no_examples"])+(rates["no_guidance"]-rates["B"])) if covered else None,
                interaction_pp=100*(rates["A"]-rates["no_guidance"]-rates["no_examples"]+rates["B"]) if covered else None,
            ))
            for a, b in COMPARISONS:
                outcomes = [{row["finding"]: row["resolved"] for row in cells[condition]["finding_outcomes"]}
                            for condition in (a, b)]
                effects.append(dict(
                    dataset=dataset, repetition=repetition, comparison=f"{a}-{b}",
                    guidance_covered_findings=covered, **paired(*outcomes),
                ))
    for row, adjusted in zip(effects, holm([row["mcnemar_exact_p"] for row in effects])):
        row["holm_p_all_comparisons"] = adjusted
    for dataset in repair_only.DATASETS:
        for a, b in COMPARISONS:
            values = [row["risk_difference"] for row in effects if row["dataset"] == dataset
                      and row["comparison"] == f"{a}-{b}" and row["risk_difference"] is not None]
            repeated.append(dict(
                dataset=dataset, comparison=f"{a}-{b}", repetitions=len(values),
                mean_risk_difference=mean(values) if values else None,
                repetition_cluster_ci95=repeated_cluster_ci(values),
            ))

    csv_table(directory / "per-run-outcomes.csv", per_run)
    csv_table(directory / "summary-by-condition.csv", conditions)
    csv_table(directory / "per-finding-outcomes.csv", findings)
    csv_table(directory / "configuration-as-run.csv", configurations)
    csv_table(directory / "outcomes-by-cwe.csv", [
        dict(model=LOCAL_MODEL, dataset=dataset, condition=condition, cwe=cwe, **count)
        for (dataset, condition, cwe), count in sorted(cwe_counts.items())
    ])
    runner.dump(directory / "matched-statistics.json", effects)
    runner.dump(directory / "factorial-effects.json", factorial)
    runner.dump(directory / "repeat-effects.json", repeated)
    runner.dump(directory / "summary.json", {
        "protocol_id": PROTOCOL, "model": LOCAL_MODEL, "completed_runs": len(runs),
        "total_findings": len(findings), "resolved_alerts": sum(row["resolved_alerts"] for row in per_run),
        "new_alerts": sum(row["new_alerts"] for row in per_run),
        "accepted_patches": sum(row["accepted_patches"] for row in per_run),
        "wall_seconds": sum(row["wall_seconds"] for row in per_run),
        "joint_security": None,
        "measurement": "CodeQL batch resolution and source-only static checks.",
        "interval_method": "Wilson descriptive run intervals and bootstrap resampling of three whole repetitions.",
        "pairing_method": "Exact McNemar on known matched findings; ambiguous duplicate identities are excluded. Holm correction across reported comparisons. Correlated findings can limit the interpretation.",
    })
    print(f"Verified and summarized {len(runs)} local Gemma runs and {len(findings)} findings.", flush=True)


if __name__ == "__main__":
    main()
