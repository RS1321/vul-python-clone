"""Compare matched published outcomes within the same validation protocol."""
import argparse
from collections import defaultdict
import csv
import gzip
import json
from pathlib import Path
from statistics import mean
import sys

from run_inventory import ROOT, digest
from verify_release import read_csv

PIPELINE = ROOT / "avr_pipeline"
sys.path.insert(0, str(PIPELINE))
from review.study_statistics import holm, paired, repeated_cluster_ci

CONTRASTS = (
    ("A", "B"), ("A", "no_guidance"), ("A", "no_examples"),
    ("A", "C"), ("A", "simple"), ("A_strict", "A"),
)


def matched_rows(runs, findings):
    outcomes = defaultdict(dict)
    for row in findings:
        if row["resolved"] in ("0", "1"):
            outcomes[row["evidence"]][row["finding_key"]] = row["resolved"] == "1"
    by_setting = defaultdict(dict)
    for run in runs:
        key = (run["model"], run["protocol"], run["dataset"], int(run["repetition"]))
        by_setting[key][run["condition"]] = run["evidence"]
    comparisons = []
    families = defaultdict(list)
    for (model, protocol, dataset, repetition), cells in by_setting.items():
        for left, right in CONTRASTS:
            if left not in cells or right not in cells:
                continue
            estimate = paired(outcomes[cells[left]], outcomes[cells[right]])
            row = {
                "model": model, "protocol": protocol, "dataset": dataset, "repetition": repetition,
                "contrast": f"{left}–{right}", "left_run": cells[left], "right_run": cells[right],
                "matched_findings": estimate["n"],
                "left_only": estimate.get("a_only"), "right_only": estimate.get("b_only"),
                "both": estimate.get("both"), "neither": estimate.get("neither"),
                "risk_difference": estimate["risk_difference"],
                "matched_odds_ratio": estimate["matched_odds_ratio"],
                "odds_ratio_boundary": estimate.get("odds_ratio_boundary"),
                "mcnemar_exact_p": estimate["mcnemar_exact_p"],
            }
            comparisons.append(row)
            families[(model, protocol)].append(row)
    for family in families.values():
        for row, adjusted in zip(family, holm([item["mcnemar_exact_p"] for item in family])):
            row["holm_p_model_protocol"] = adjusted
    return comparisons


def repeated_rows(comparisons):
    grouped = defaultdict(list)
    for row in comparisons:
        if row["risk_difference"] is not None:
            key = tuple(row[field] for field in ("model", "protocol", "dataset", "contrast"))
            grouped[key].append(row["risk_difference"])
    results = []
    for (model, protocol, dataset, contrast), estimates in grouped.items():
        interval = repeated_cluster_ci(estimates)
        low, high = interval if interval is not None else (None, None)
        results.append({
            "model": model, "protocol": protocol, "dataset": dataset, "contrast": contrast,
            "matched_repetitions": len(estimates), "mean_risk_difference": mean(estimates),
            "bootstrap_95_low": low, "bootstrap_95_high": high,
        })
    return results


def save(path, rows):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "wt", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=PIPELINE / "public_results/study420")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = args.output or args.results
    output.mkdir(parents=True, exist_ok=True)
    comparisons = matched_rows(read_csv(args.results / "run_results.csv"),
                               read_csv(args.results / "finding_outcomes.csv.gz"))
    contrasts = repeated_rows(comparisons)
    save(output / "matched_comparisons.csv.gz", comparisons)
    save(output / "repeat_effects.csv", contrasts)
    names = ("matched_comparisons.csv.gz", "repeat_effects.csv")
    metadata = {"matched_comparisons": len(comparisons), "repeat_effects": len(contrasts),
                "files": {name: digest(output / name) for name in names}}
    (output / "analysis_manifest.json").write_text(
        json.dumps(metadata, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    print(f"Generated {len(comparisons)} matched comparisons and {len(contrasts)} repeated summaries.")


if __name__ == "__main__":
    main()

