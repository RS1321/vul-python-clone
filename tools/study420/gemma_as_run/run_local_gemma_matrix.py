"""Rerun the complete pinned Gemma design using its official local QAT model."""

import argparse
from contextlib import contextmanager
from hashlib import file_digest
from itertools import product
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
from unittest.mock import patch

import requests

from run_free_gemma import (
    GemmaClient, LOCAL_MODEL, MODEL_REVISION, MODEL_SHA256, PIPELINE, WORK,
    loopback_session, read, repair_only, require_budget_safe_resume,
    require_resume_source, run_name, runner, verify_snapshot,
)
from review.repair_only_plan import STATUS, STATUS_SHA256


PROTOCOL = "review2-repair-only-local-gemma-q4-full-v1"
ORIGINAL_MODEL = "gemma-4-26b-a4b-it"
RUNTIME = WORK / ".repair-runtime" / "gemma-local"
SERVER = RUNTIME / "llama-b13045-vulkan" / "llama-server.exe"
WEIGHTS = RUNTIME / "gemma-4-26B_q4_0-it.gguf"
OUTPUT = WORK / "gemma-local-repair-only-results"
HOST, PORT = "127.0.0.1", 18088
ADDRESS = f"http://{HOST}:{PORT}"
CONTEXT = 16384
DEVICE = "Vulkan1"
KV_CACHE = "q8_0"


def design():
    if runner.digest(STATUS) != STATUS_SHA256:
        raise ValueError("The original experiment matrix changed")
    cells = [row for row in read(STATUS)["cells"]
             if (row["provider"], row["model"]) == ("gemini", ORIGINAL_MODEL)]
    keys = {(row["dataset"], row["condition"], row["repetition"]) for row in cells}
    expected = set(product(repair_only.DATASETS, runner.CONDITIONS, (1, 2, 3)))
    if keys != expected or len(cells) != len(expected) or len(cells) != 84:
        raise ValueError("Expected all 84 unique Gemma experiment cells")
    # Establish an A run first, then cover the original interrupted and absent cells.
    return sorted(cells, key=lambda row: (
        0 if (row["dataset"], row["condition"], row["repetition"]) == ("synthetic", "A", 1)
        else 1 if row["status"] != "complete" else 2
    ))


def settings(cell, original):
    dataset = cell["dataset"]
    inputs = WORK / "avr_pipeline"
    args = argparse.Namespace(
        repo=inputs / "benchmarks" / dataset,
        sarif=inputs / "review_results" / f"baseline-{dataset}" / "scan.sarif",
        out=OUTPUT / run_name(cell),
        dataset=dataset, condition=cell["condition"], repetition=cell["repetition"],
        provider="local", model=LOCAL_MODEL,
        max_tokens=original["max_tokens"], context_profile=original["context_profile"],
        guidance_library=PIPELINE / "llm/guidance_library.review-2.json",
        pytest_args=repair_only.SOURCE_CHECKS, codeql=None, zap=None, limit=None,
        cross_file_only=False, checkpoint_rescan=False, rescan=True, resume=False,
    )
    return args


@contextmanager
def local_provider():
    if not SERVER.is_file() or not WEIGHTS.is_file():
        raise ValueError("The verified Gemma model and llama.cpp executable are required")
    with WEIGHTS.open("rb") as file:
        if file_digest(file, "sha256").hexdigest() != MODEL_SHA256:
            raise ValueError("The local weights do not match Google's pinned checkpoint")
    with socket.socket() as listener:
        listener.bind((HOST, PORT))
    server_args = [
        "--model", str(WEIGHTS), "--alias", LOCAL_MODEL, "--host", HOST, "--port", str(PORT),
        "--device", DEVICE, "--fit", "on", "--fit-target", "1024",
        "--ctx-size", str(CONTEXT), "--parallel", "1", "--flash-attn", "on",
        "--cache-type-k", KV_CACHE, "--cache-type-v", KV_CACHE, "--no-context-shift",
        "--reasoning-budget", "0", "--chat-template-kwargs", json.dumps({"enable_thinking": False}),
    ]
    environment = {
        key: value for key, value in os.environ.items()
        if not re.search(r"(api.?key|token|secret|password|credential|access.?key)", key, re.I)
        and not key.startswith(("LLAMA_", "GGML_"))
    }
    profile = {
        "engine": "llama.cpp b13045 Vulkan", "engine_sha256": runner.digest(SERVER),
        "model_revision": MODEL_REVISION, "weights_sha256": MODEL_SHA256,
        "quantization": "QAT Q4_0", "context_tokens": CONTEXT,
        "device": DEVICE, "device_memory_margin_mib": 1024, "kv_cache": KV_CACHE,
        "reasoning_budget": 0, "enable_thinking": False, "server_args": server_args[2:],
    }
    OUTPUT.mkdir(parents=True, exist_ok=True)
    log_path = OUTPUT / "llama-server.log"
    log_start = log_path.stat().st_size if log_path.exists() else 0
    with log_path.open("a", encoding="utf-8") as log:
        process = subprocess.Popen(
            [str(SERVER), *server_args], cwd=RUNTIME, env=environment,
            stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 600
            with loopback_session() as session:
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise RuntimeError(f"The local server exited with code {process.returncode}; see llama-server.log.")
                    try:
                        response = session.get(ADDRESS + "/v1/models", timeout=3, allow_redirects=False)
                        if response.ok and {item["id"] for item in response.json().get("data", [])} == {LOCAL_MODEL}:
                            break
                    except (requests.RequestException, ValueError):
                        pass
                    time.sleep(2)
                else:
                    raise RuntimeError("The local Gemma model did not become ready. See llama-server.log.")
            with log_path.open("rb") as stream:
                stream.seek(log_start)
                startup = stream.read().decode("utf-8", errors="replace")
            actual_context = re.findall(r"n_ctx_slot\s*=\s*(\d+)", startup)
            if not actual_context or int(actual_context[-1]) != CONTEXT:
                raise RuntimeError("The local context window does not match the declared serving profile")
            layers = re.findall(r"offloaded (\d+)/(\d+) layers", startup, flags=re.I)
            profile["offloaded_layers"] = [int(value) for value in layers[-1]] if layers else None
            started = time.monotonic()
            smoke = GemmaClient("local", LOCAL_MODEL, 0.1, 64).chat_completion(
                [{"role": "user", "content": "Reply only with READY."}], "Reply with the requested word."
            )
            if "READY" not in smoke["content"].upper():
                raise RuntimeError("The verified local Gemma model returned unexpected smoke-test text")
            print(f"Verified local Gemma, smoke response in {time.monotonic() - started:.1f}s.", flush=True)
            runner.dump(OUTPUT / "serving-profile.json", profile)
            yield profile
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def run(args, profile):
    prior = read(args.out / "manifest.json")
    if (args.out / "source").exists():
        if prior.get("protocol_id") != PROTOCOL or prior.get("status") not in {"interrupted_api_error", "patching_complete"}:
            raise ValueError(f"Saved source needs checkpoint verification: {args.out.name}")
        if prior.get("serving_profile") != profile:
            raise ValueError("The saved run used a different serving profile")
        require_resume_source(args.out)
        require_budget_safe_resume(args.out, preserve_replies=True)
        args.resume = True
    repair_only.verify_input(args.repo, args.sarif, runner.checked, args.dataset)
    policy = PIPELINE / "review/repair-only-policy.json"
    policy_hash = runner.digest(policy)
    implementation = runner.implementation_hashes()
    implementation.update({
        "review/repair_only.py": runner.digest(PIPELINE / "review/repair_only.py"),
        "review/repair-only-policy.json": policy_hash,
        "run_free_gemma.py": runner.digest(WORK / "run_free_gemma.py"),
        "run_local_gemma_matrix.py": runner.digest(__file__),
    })
    original_dump, original_digest, original_scan = runner.dump, runner.digest, runner.scan
    started = time.monotonic()
    scan_seconds = prior.get("scan_seconds", 0)

    def scan(*args, **kwargs):
        nonlocal scan_seconds
        scan_start = time.monotonic()
        try:
            return original_scan(*args, **kwargs)
        finally:
            scan_seconds += time.monotonic() - scan_start

    def write(path, value):
        if path == args.out / "manifest.json":
            value.update(
                protocol_id=PROTOCOL, dataset=args.dataset, validation_mode="source_only",
                validation_settings=runner.CONDITIONS[args.condition], test_policy_sha256=policy_hash,
                scope="full local Gemma QAT matrix", serving_profile=profile,
                wall_seconds=prior.get("wall_seconds", 0) + time.monotonic() - started,
                scan_seconds=scan_seconds,
            )
        original_dump(path, value)

    with patch.dict(os.environ, {"AVR_LOCAL_REQUEST_TIMEOUT": "1800"}), patch.multiple(
        runner, LLMClient=GemmaClient, behavioral_oracle=lambda source: None,
        test_run=lambda workspace, selectors, report: repair_only.source_checks(args.repo, workspace, selectors, report),
        implementation_hashes=lambda: implementation, dump=write, scan=scan,
        digest=lambda path: policy_hash if Path(path) == PIPELINE / "review/test-policy.json" else original_digest(path),
    ):
        manifest = runner.run(args)
    report = repair_only.portable_report(args.out, manifest)
    for key in ("serving_profile", "wall_seconds", "scan_seconds"):
        report[key] = manifest[key]
    repair_only.assert_safe(report)
    runner.dump(args.out / "repair-only-report.json", report)
    return report


def checkpoint(args):
    manifest = read(args.out / "manifest.json")
    report = read(args.out / "repair-only-report.json")
    status = manifest.get("status", "not_started")
    if status == "complete" and (report.get("status") != "complete" or not report.get("sast")):
        raise ValueError(f"Completed run lacks validated CodeQL evidence: {args.out.name}")
    findings = manifest.get("processed_findings", 0)
    if status in ("interrupted_api_error", "interrupted_validator_error"):
        findings = max(findings - 1, 0)
    return {
        "dataset": args.dataset, "condition": args.condition, "repetition": args.repetition,
        "status": status, "completed_findings": findings,
        "selected_findings": manifest.get("selected_findings"), "wall_seconds": manifest.get("wall_seconds"),
        "resolved": (report.get("sast") or {}).get("resolved_findings"),
        "report": str(args.out / "repair-only-report.json") if report else None,
    }


def save_progress(pending):
    cells = {args.out.name: checkpoint(args) for args in pending}
    counts = {
        status: sum(row["status"] == status for row in cells.values())
        for status in ("complete", "not_started", "running", "interrupted_api_error",
                       "interrupted_validator_error", "patching_complete")
    }
    runner.dump(OUTPUT / "queue-progress.json", {
        "protocol_id": PROTOCOL, "model": LOCAL_MODEL, "total_runs": 84,
        "counts": counts, "cells": cells,
    })
    return counts["complete"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-inputs", action="store_true")
    options = parser.parse_args()
    original = read(PIPELINE / "review/study-protocol.validated.json")
    verify_snapshot(PIPELINE, original)
    cells = [settings(cell, original) for cell in design()]
    for dataset in repair_only.DATASETS:
        example = next(args for args in cells if args.dataset == dataset)
        repair_only.verify_input(example.repo, example.sarif, runner.checked, dataset)
        findings = len(runner.contexts(example.repo, example.sarif))
        print(f"{dataset}: 21 cells, {findings} findings per cell, {example.max_tokens} reply tokens.", flush=True)
    if options.check_inputs:
        return
    done = save_progress(cells)
    if done == len(cells):
        print("All 84 local Gemma cells already complete.", flush=True)
        return
    with local_provider() as profile:
        for args in cells:
            if checkpoint(args)["status"] == "complete":
                continue
            print(f"Local Gemma {done}/84 complete. Starting {args.out.name}.", flush=True)
            try:
                report = run(args, profile)
            finally:
                done = save_progress(cells)
            if report["status"] != "complete" or not report.get("sast"):
                print(f"Stopped at {args.out.name}. Saved status: {report['status']}.", flush=True)
                raise SystemExit(2)
            print(f"Verified {done}/84: {args.out.name}, {report['wall_seconds']:.1f}s.", flush=True)
    if done != len(cells):
        raise RuntimeError("The matrix finished without 84 validated results")


if __name__ == "__main__":
    main()
