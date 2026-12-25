"""Read and reconcile one result for each of the 420 planned study settings."""
import csv
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import file_digest
from itertools import product
import json
from pathlib import Path
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[2]
BASELINES = {"synthetic": 29, "pygoat": 62, "vampi": 3, "flask-webgoat": 7}
CONDITIONS = ("A", "B", "no_guidance", "no_examples", "C", "simple", "A_strict")
MODELS = {
    "qwen2.5-coder-0.5b-instruct-q4km": "Qwen2.5-Coder 0.5B",
    "qwen2.5-coder-1.5b-instruct-q4km": "Qwen2.5-Coder 1.5B",
    "qwen2.5-coder-3b-instruct-q4km": "Qwen2.5-Coder 3B",
    "qwen2.5-coder-7b-instruct-q4km": "Qwen2.5-Coder 7B",
    "google/gemma-4-26b-a4b-it-qat-q4_0": "Local Gemma 4 26B-A4B",
}
ORIGINAL_PROTOCOL = "R2"
FOLLOW_UP_PROTOCOL = "SO"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    with path.open("rb") as handle:
        return file_digest(handle, "sha256").hexdigest()


def key(row):
    return (row["model"], row["dataset"], row["condition"], int(row["repetition"]))


@dataclass(frozen=True)
class Run:
    model: str
    dataset: str
    condition: str
    repetition: int
    protocol: str
    evidence: str
    baseline: int
    accepted: int
    resolved: int
    new: int
    regressions: int | None
    old_behavior: int | None
    behavior: str | None
    joint_success: int | None
    joint_assessed: int | None
    static_check: str | None

    @property
    def identity(self):
        return self.model, self.dataset, self.condition, self.repetition


def process_original(snapshot, original):
    tracked = {row["path"]: row["sha256"] for row in load(original / "export-manifest.json")["files"]}
    for name in ("study-status.json", "per-finding-outcomes.csv", "configuration-as-run.json"):
        if digest(original / name) != tracked[name]:
            raise ValueError(f"Frozen publication evidence changed: {name}")

    selected = [row for row in snapshot["cells"] if row["provider"] == "local" and row["status"] == "complete"]
    assert len(selected) == 243 and all(len(row["runs"]) == 1 for row in selected)
    fingerprints = {row["runs"][0]: row for row in selected}
    configurations = {row["run"]: row for row in load(original / "configuration-as-run.json")
                      if row["run"] in fingerprints}
    assert configurations.keys() == fingerprints.keys()
    assert all(row["status"] == "complete" and row["max_tokens"] == 8192
               for row in configurations.values())

    grouped = defaultdict(list)
    with (original / "per-finding-outcomes.csv").open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["run"] in fingerprints:
                grouped[row["run"]].append(row)
    assert grouped.keys() == fingerprints.keys()

    runs = []
    for run_id, cell in fingerprints.items():
        model, dataset, condition, repetition = key(cell)
        rows = grouped[run_id]
        baseline = BASELINES[dataset]
        assert len(rows) == baseline and len({row["finding"] for row in rows}) == baseline
        assert all(key(row) == (model, dataset, condition, repetition) for row in rows)
        assert sum(row["accepted"] == "True" for row in rows) == cell["accepted"]
        lower = sum(row["resolved"] == "True" for row in rows)
        unknown_resolutions = sum(not row["resolved"] for row in rows)
        assert lower <= cell["resolved"] <= lower + unknown_resolutions
        test_info = {row["test_change"] for row in rows}
        behavior_info = {row["behavioral_assertions_pass"] for row in rows}
        assert len(test_info) == len(behavior_info) == 1
        tests = json.loads(test_info.pop())
        measured = tests["status"] == "measured"
        behavior = {"True": "Pass", "False": "Fail", "": None}[behavior_info.pop()]
        joint = Counter(row["joint_security"] for row in rows)
        assert set(joint) <= {"True", "False", ""}
        runs.append(Run(
            model, dataset, condition, repetition, ORIGINAL_PROTOCOL, run_id,
            baseline, cell["accepted"], cell["resolved"], cell["new_alerts"],
            tests["regressions"] if measured else None,
            tests["old_behavior_failures"] if measured else None, behavior,
            joint["True"], joint["True"] + joint["False"], None,
        ))
    return runs


def source_run(report, protocol_id, run_id):
    model, dataset, condition, repetition = key(report)
    assert report["protocol_id"] == protocol_id and report["status"] == "complete"
    assert report["validation_mode"] == "source_only" and report["max_tokens"] == 8192
    assert report["library_version"] == "review-2"
    assert report["context_profile"] == "compact"
    counts = report["sast"]
    outcomes = report["finding_outcomes"]
    baseline = BASELINES[dataset]
    assert baseline == counts["baseline_findings"] == len(outcomes)
    assert len({row["finding"] for row in outcomes}) == baseline
    assert report["accepted_patches"] == sum(row["accepted"] is True for row in outcomes)
    assert all(row["joint_security"] is None and row["runtime_test_change"] is None
               and row["behavioral_assertions_pass"] is None for row in outcomes)
    lower = sum(row["resolved"] is True for row in outcomes)
    unknown_resolutions = sum(row["resolved"] is None for row in outcomes)
    assert lower <= counts["resolved_findings"] <= lower + unknown_resolutions
    checks = report["post_tests"]
    assert checks["validation"] == "source_only" and not checks["infrastructure_error"]
    return Run(
        model, dataset, condition, repetition, FOLLOW_UP_PROTOCOL, run_id,
        baseline, report["accepted_patches"], counts["resolved_findings"], counts["new_findings"],
        None, None, None, None, None, {"passed": "Pass", "failed": "Fail"}[checks["status"]],
    )


def process_qwen(qwen_reports):
    tracker = load(qwen_reports / "qwen-ci-progress.json")
    records = [(artifact, row) for artifact, row in tracker["reports"].items() if row["status"] == "complete"]
    assert len(records) == tracker["counts"]["complete"] == 93
    runs = []
    for artifact, record in records:
        cache = qwen_reports / "qwen-artifacts"
        path = cache / record["file"]
        archive_path = cache / f"{artifact}.zip"
        if digest(archive_path) != record["sha256"] or path.stem != record["cell"]:
            raise ValueError(f"Verified Qwen archive changed: {path.name}")
        with ZipFile(archive_path) as archive:
            files = [item for item in archive.infolist() if not item.is_dir()]
            assert len(files) == 1 and Path(files[0].filename).name == "repair-only-report.json"
            report = json.loads(archive.read(files[0]))
        if report != load(path):
            raise ValueError(f"Extracted Qwen record differs from the archive: {path.name}")
        runs.append(source_run(report, "review2-repair-only-v1", path.stem))
    return runs


def process_local_gemma(gemma_reports):
    progress = load(gemma_reports / "queue-progress.json")
    assert progress["counts"]["complete"] == progress["total_runs"] == 84
    runs = []
    serving_profiles = set()
    for run_id, row in progress["cells"].items():
        assert row["status"] == "complete"
        directory = gemma_reports / run_id
        manifest = load(directory / "manifest.json")
        report = load(directory / "repair-only-report.json")
        scan = directory / "post-sast" / "scan.sarif"
        assert manifest["status"] == "complete"
        assert manifest["serving_profile"] == report["serving_profile"]
        assert digest(scan) == load(scan.with_name("scan-provenance.json"))["sarif_sha256"]
        assert all(report[field] == row[field] for field in ("dataset", "condition", "repetition"))
        serving_profiles.add(json.dumps(report["serving_profile"], sort_keys=True))
        runs.append(source_run(report, progress["protocol_id"], run_id))
    assert len(serving_profiles) == 1
    return runs


def all_runs(original, qwen_reports, gemma_reports):
    snapshot = load(original / "study-status.json")
    assert (snapshot["completed_cells"], snapshot["planned_cells"]) == (314, 420)
    original_qwen = process_original(snapshot, original)
    follow_up_qwen = process_qwen(qwen_reports)
    local_gemma = process_local_gemma(gemma_reports)
    missing_qwen = {key(row) for row in snapshot["cells"] if row["provider"] == "local"
                    and row["status"] != "complete"}
    assert {run.identity for run in follow_up_qwen} == missing_qwen
    runs = original_qwen + follow_up_qwen + local_gemma
    expected = set(product(MODELS, BASELINES, CONDITIONS, (1, 2, 3)))
    assert len(runs) == len(expected) == 420
    assert {run.identity for run in runs} == expected
    assert len({run.evidence for run in runs}) == 420
    return sorted(runs, key=lambda run: (list(MODELS).index(run.model), list(BASELINES).index(run.dataset),
                                         CONDITIONS.index(run.condition), run.repetition))


def summarize(runs):
    return {
        "runs": len(runs),
        "baseline": sum(run.baseline for run in runs),
        "resolved": sum(run.resolved for run in runs),
        "new": sum(run.new for run in runs),
        "accepted": sum(run.accepted for run in runs),
        "joint_success": sum(run.joint_success or 0 for run in runs),
        "joint_assessed": sum(run.joint_assessed or 0 for run in runs),
        "regressions": sum(run.regressions or 0 for run in runs),
        "old_behavior": sum(run.old_behavior or 0 for run in runs),
        "runtime_tested": sum(run.regressions is not None for run in runs),
        "behavior_tested": sum(run.behavior is not None for run in runs),
        "behavior_pass": sum(run.behavior == "Pass" for run in runs),
        "static_pass": sum(run.static_check == "Pass" for run in runs),
    }



