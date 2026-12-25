"""Export the verified final 420-run matrix without raw model or scanner data."""
import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import asdict
import gzip
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re

from run_inventory import (
    BASELINES, CONDITIONS, MODELS, ROOT, all_runs, digest, load, summarize,
)


RUN_FIELDS = (
    "model", "dataset", "condition", "repetition", "protocol", "evidence", "baseline",
    "accepted", "resolved", "new", "regressions", "old_behavior", "behavior",
    "joint_success", "joint_assessed", "static_check", "configuration",
)
FINDING_FIELDS = (
    "evidence", "finding_key", "cwe", "accepted", "resolved", "resolution_identity",
    "attempts", "regressions", "old_behavior", "behavior_pass", "joint_security",
)
IDENTITY_FIELDS = (
    "source_commit", "sarif_sha256", "library_version", "library_sha256", "max_tokens",
    "temperature", "context_profile", "minimality_policy", "test_policy_sha256",
    "behavioral_test_sha256", "lint_environment_sha256", "local_request_timeout_seconds",
)
POLICY_FIELDS = ("guidance", "examples", "gates", "attempts", "tests", "simple")
SERVING_FIELDS = (
    "engine", "engine_sha256", "model_revision", "weights_sha256", "quantization",
    "context_tokens", "device", "device_memory_margin_mib", "kv_cache", "reasoning_budget",
    "enable_thinking", "offloaded_layers",
)
PROTOCOLS = {
    "R2": "Original Review-2 Qwen with runtime outcomes where measured",
    "SO-Qwen": "Source-only Qwen follow-up for previously incomplete settings",
    "SO-Gemma": "Source-only matrix with the pinned local Gemma checkpoint",
}


def protocol_label(run):
    if run.protocol == "R2":
        return "R2"
    return "SO-Gemma" if run.model.startswith("google/") else "SO-Qwen"


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


def csv_bytes(rows, fields):
    buffer = StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def write_csv(path, rows):
    path.write_bytes(csv_bytes(rows, tuple(rows[0])))


def select(record, names):
    return {key: record[key] for key in names if record.get(key) is not None}


def configuration(report, run):
    profile = select(report, IDENTITY_FIELDS)
    profile["validation"] = select(report.get("validation_settings") or report.get("settings") or {}, POLICY_FIELDS)
    profile["implementation_sha256"] = report["implementation_sha256"]
    profile["protocol"] = protocol_label(run)
    if "serving_profile" in report:
        profile["serving"] = select(report["serving_profile"], SERVING_FIELDS)
    return profile


def configuration_key(profile):
    payload = json.dumps(profile, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256(payload).hexdigest()[:20]


def tri(value):
    if value in (True, False, "True", "False"):
        return int(value is True or value == "True")
    if value in (None, ""):
        return None
    raise ValueError(f"Unexpected finding flag {value!r}")


def finding(run, row, original):
    changed = json.loads(row["test_change"]) if original else {}
    dataset_and_id = f"{run.dataset}\0{row['finding']}".encode("utf-8")
    cwe = row.get("cwe")
    if cwe and not re.fullmatch(r"CWE-\d+", cwe):
        raise ValueError(f"Invalid CWE identifier in {run.evidence}")
    return {
        "evidence": run.evidence,
        "finding_key": sha256(dataset_and_id).hexdigest()[:24],
        "cwe": cwe,
        "accepted": tri(row["accepted"]),
        "resolved": tri(row["resolved"]),
        "resolution_identity": row["resolution_identity"],
        "attempts": int(row["attempts"]),
        "regressions": changed.get("regressions"),
        "old_behavior": changed.get("old_behavior_failures"),
        "behavior_pass": tri(row["behavioral_assertions_pass"]),
        "joint_security": tri(row["joint_security"]),
    }


def read_original(original, wanted):
    records = {
        row["run"]: row for row in load(original / "configuration-as-run.json") if row["run"] in wanted
    }
    grouped = defaultdict(list)
    with (original / "per-finding-outcomes.csv").open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["run"] in wanted:
                grouped[row["run"]].append(row)
    return records, grouped


def totals(runs, per):
    grouped = defaultdict(list)
    for run in runs:
        grouped[tuple(field(run) for _, field in per)].append(run)
    return [
        {**dict(zip((name for name, _ in per), identity)), **summarize(group)}
        for identity, group in grouped.items()
    ]


def extract(runs, original, qwen, gemma, pins):
    original_cfg, original_rows = read_original(original, {run.evidence for run in runs if run.protocol == "R2"})
    configs = {}
    result_rows = []
    finding_rows = []
    for run in runs:
        if run.protocol == "R2":
            report, rows = original_cfg[run.evidence], original_rows[run.evidence]
        else:
            path = (gemma / run.evidence / "repair-only-report.json" if run.model.startswith("google/")
                    else qwen / "qwen-artifacts" / f"{run.evidence}.json")
            report = load(path)
            rows = report["finding_outcomes"]
        config = configuration(report, run)
        for field in ("source_commit", "sarif_sha256"):
            if config[field] != pins[run.dataset][field]:
                raise ValueError(f"{run.evidence} differs from the registered dataset pin ({field})")
        key = configuration_key(config)
        configs[key] = config
        result_rows.append({**asdict(run), "protocol": protocol_label(run), "configuration": key})
        finding_rows.extend(finding(run, row, run.protocol == "R2") for row in rows)
    return result_rows, finding_rows, configs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", type=Path, default=ROOT / "avr_pipeline/public_results/review2")
    parser.add_argument("--pins", type=Path, default=ROOT / "avr_pipeline/review_results")
    parser.add_argument("--qwen-results", type=Path, required=True)
    parser.add_argument("--gemma-results", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    runs = all_runs(args.original, args.qwen_results, args.gemma_results)
    pins = {}
    for dataset in BASELINES:
        record = load(args.pins / f"baseline-{dataset}" / "dataset-manifest.json")
        pins[dataset] = select(record, ("source_url", "source_commit", "sarif_sha256"))
        pins[dataset]["baseline_findings"] = BASELINES[dataset]
    rows, findings, configurations = extract(runs, args.original, args.qwen_results, args.gemma_results, pins)
    assert len(findings) == 10605
    assert Counter(row["protocol"] for row in rows) == {"R2": 243, "SO-Qwen": 93, "SO-Gemma": 84}
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    (output / "run_results.csv").write_bytes(csv_bytes(rows, RUN_FIELDS))
    (output / "finding_outcomes.csv.gz").write_bytes(gzip.compress(csv_bytes(findings, FINDING_FIELDS), mtime=0))
    model_protocol = totals(runs, (("model", lambda run: run.model), ("protocol", protocol_label)))
    condition_protocol = totals(
        runs, (("model", lambda run: run.model), ("protocol", protocol_label),
               ("dataset", lambda run: run.dataset), ("condition", lambda run: run.condition)),
    )
    write_csv(output / "summary_by_model.csv", model_protocol)
    write_csv(output / "summary_by_condition.csv", condition_protocol)
    write_json(output / "configurations.json", configurations)
    write_json(output / "dataset_pins.json", pins)
    manifest = {
        "study": "AVR-420-v1",
        "runs": len(rows),
        "finding_outcomes": len(findings),
        "conditions": CONDITIONS,
        "models": MODELS,
        "protocols": PROTOCOLS,
        "original_review2_status_sha256": digest(args.original / "study-status.json"),
        "files": [
            {"path": name, "bytes": (output / name).stat().st_size, "sha256": digest(output / name)}
            for name in ("run_results.csv", "finding_outcomes.csv.gz", "summary_by_model.csv",
                         "summary_by_condition.csv", "configurations.json", "dataset_pins.json")
        ],
    }
    write_json(output / "manifest.json", manifest)
    print(f"Exported {len(rows)} runs and {len(findings)} finding observations.")


if __name__ == "__main__":
    main()

