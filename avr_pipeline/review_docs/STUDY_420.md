# Reproducing AVR 420

The published study combines 243 original Review-2 Qwen runs, 93 source-only Qwen runs, and 84 source-only local Gemma runs. Use the protocol column in the [run inventory](../public_results/study420/run_results.csv) when comparing outcomes.

## Verify or analyse the archived results

From the repository root with Python 3.11 or later:

```bash
python tools/study420/verify_release.py
python tools/study420/analyze_results.py --output .review-study-analysis
```

The commands read the public measurements without starting benchmark applications or making inference requests. The [data dictionary](../public_results/study420/RESULTS.md) explains the outcome columns and unknown values.

With Matplotlib installed, run `python tools/study420/plot_results.py` to regenerate the alert-resolution figure from the published model summary.

An archive holder can rebuild the export from the original Review-2 publication files, the Qwen receipts and accompanying ZIPs and JSON reports, and the local Gemma manifests, reports and CodeQL scan provenance:

```bash
python tools/study420/export_results.py \
  --qwen-results /path/to/repair-only-results \
  --gemma-results /path/to/gemma-local-repair-only-results \
  --output /path/to/public-export
```

The export checks the Qwen archive hashes and local Gemma SARIF hashes, reconciles the 420 settings and validates the pinned input identifiers. It writes a portable run inventory, per-finding table, configurations and checksummed manifest.

## Source-only runner setup

Use Python 3.12 for the pipeline and install the dependencies in [requirements-lock.txt](../requirements-lock.txt). The recorded scan uses CodeQL CLI 2.27.4 and the security-extended query suite from `codeql/python-queries@1.9.0`. Set `CODEQL_BIN` and `CODEQL_PACK_ROOT` to point to those local tools. The runner checks the source commit and exact baseline SARIF bytes.

From the repository root:

```bash
python avr_pipeline/review/prepare_inputs.py
python avr_pipeline/review/repair_only_plan.py --provider local --batch all
```

The first command prepares pinned benchmark clones. The second prints the 93 Qwen follow-up settings selected from the frozen Review-2 snapshot. The [Qwen workflow](../../.github/workflows/avr-repair-only.yml) records its inference and source-only runner settings.

### Recorded local Gemma execution

The [Gemma scripts](../../tools/study420/gemma_as_run/) use the recorded Windows directory layout. The byte hashes for `run_free_gemma.py` and `run_local_gemma_matrix.py` match the implementation hashes in the completed report records. The study used llama.cpp b13045 Vulkan and Gemma 4 26B-A4B Instruct QAT Q4_0. The model revision and weight, engine and policy checksums are in the [recorded configurations](../public_results/study420/configurations.json).

Use a checkout named `AVR-Repair-Only` with the pinned inputs already prepared. From the checkout root in Windows PowerShell:

```powershell
$pipeline = (Resolve-Path -LiteralPath '.\avr_pipeline').Path
$work = Join-Path (Get-Item -LiteralPath '.').Parent.FullName 'AVR-Report-Work'
New-Item -ItemType Directory -Path $work -Force | Out-Null
Copy-Item -Path '.\tools\study420\gemma_as_run\*.py' -Destination $work
if (-not (Test-Path -LiteralPath (Join-Path $work 'avr_pipeline'))) {
    New-Item -ItemType Junction -Path (Join-Path $work 'avr_pipeline') -Target $pipeline
}
python (Join-Path $work 'run_local_gemma_matrix.py') --check-inputs
```

For inference, place the pinned model at `.repair-runtime/gemma-local/gemma-4-26B_q4_0-it.gguf` and the matching executable and runtime libraries at `.repair-runtime/gemma-local/llama-b13045-vulkan/`, relative to `AVR-Report-Work`. The recorded script uses device `Vulkan1` and serves on loopback. Optional dependency interpreters for PyGoat and VAmPI can be supplied through `AVR_PYGOAT_PYTHON` and `AVR_VAMPI_PYTHON`, using the corresponding lock files.

Run the same matrix script without `--check-inputs` to generate repairs and run the final static comparison. It saves each checkpoint under `gemma-local-repair-only-results/` inside `AVR-Report-Work`. The local summarizer verifies the resulting reports and generates descriptive summaries and paired analyses. Changes to model weights, engine version, serving profile or gates change the run configuration.

The [original Review-2 reproduction guide](REPRODUCING_REVIEW2.md) covers the frozen original protocol. The historical hosted Gemma runs and the independent agent baseline do not contribute rows to the final 420-run inventory.
