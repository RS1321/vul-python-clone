"""Verify the public 420-run export using only the Python standard library."""
import argparse
from collections import Counter, defaultdict
import csv
import gzip
from itertools import product
from pathlib import Path

from run_inventory import BASELINES, CONDITIONS, MODELS, ROOT, digest, load


def read_csv(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", default=ROOT / "avr_pipeline/public_results/study420")
    directory = parser.parse_args().directory
    manifest = load(directory / "manifest.json")
    for item in manifest["files"]:
        path = directory / item["path"]
        require(path.stat().st_size == item["bytes"] and digest(path) == item["sha256"],
                f"Integrity check failed for {path.name}")
    runs = read_csv(directory / "run_results.csv")
    findings = read_csv(directory / "finding_outcomes.csv.gz")
    settings = load(directory / "configurations.json")
    pins = load(directory / "dataset_pins.json")
    require(len(runs) == manifest["runs"] == 420, "Expected 420 run records")
    require(len(findings) == manifest["finding_outcomes"] == 10605, "Expected 10,605 per-finding observations")
    conditions = {(row["model"], row["dataset"], row["condition"], int(row["repetition"])) for row in runs}
    require(conditions == set(product(MODELS, BASELINES, CONDITIONS, (1, 2, 3))),
            "Experiment grid has a missing or repeated setting")
    require(Counter(row["protocol"] for row in runs) == {"R2": 243, "SO-Qwen": 93, "SO-Gemma": 84},
            "Unexpected protocol coverage")
    by_run = defaultdict(list)
    for row in findings:
        by_run[row["evidence"]].append(row)
    require(len(set(row["evidence"] for row in runs)) == len(by_run) == 420, "Unexpected run identity coverage")

    summary = defaultdict(Counter)
    by_condition = defaultdict(Counter)
    for row in runs:
        profile = settings[row["configuration"]]
        pin = pins[row["dataset"]]
        require(all(profile[field] == pin[field] for field in ("source_commit", "sarif_sha256")),
                f"Dataset pin differs for {row['evidence']}")
        require(profile["protocol"] == row["protocol"] and profile["max_tokens"] == 8192,
                f"Configuration differs for {row['evidence']}")
        if row["protocol"] != "R2":
            require(not any(row[field] for field in (
                "regressions", "old_behavior", "behavior", "joint_success", "joint_assessed"
            )), f"Unexpected runtime count for {row['evidence']}")
        observed = by_run[row["evidence"]]
        require(len(observed) == len({item["finding_key"] for item in observed})
                == int(row["baseline"]) == BASELINES[row["dataset"]],
                f"Finding coverage differs for {row['evidence']}")
        require(sum(item["accepted"] == "1" for item in observed) == int(row["accepted"]),
                f"Patch counts differ for {row['evidence']}")
        known = sum(item["resolved"] == "1" for item in observed)
        ambiguous = sum(not item["resolved"] for item in observed)
        require(known <= int(row["resolved"]) <= known + ambiguous,
                f"Alert counts differ for {row['evidence']}")
        metrics = {"runs": 1, **{key: int(row[key]) for key in ("baseline", "resolved", "new", "accepted")}}
        summary[(row["model"], row["protocol"])].update(metrics)
        by_condition[(row["model"], row["protocol"], row["dataset"], row["condition"])].update(metrics)
    for filename, groups, dimensions in (
        ("summary_by_model.csv", summary, ("model", "protocol")),
        ("summary_by_condition.csv", by_condition, ("model", "protocol", "dataset", "condition")),
    ):
        records = read_csv(directory / filename)
        require(len(records) == len(groups), f"Unexpected number of rows in {filename}")
        for row in records:
            totals = groups[tuple(row[column] for column in dimensions)]
            require(totals and all(value == int(row[key]) for key, value in totals.items()),
                    f"Summary disagrees with run records in {filename}")
    print(f"Verified {len(runs)} runs, {len(findings)} finding observations and both summary tables.")


if __name__ == "__main__":
    main()

