# AVR — Automated Vulnerability Remediation

AVR evaluates model-generated repairs for Python web applications. CodeQL identifies baseline findings, a language model proposes source edits, and the pipeline records patch acceptance and the results of a final CodeQL scan. The benchmark uses pinned source revisions and isolated working copies.

## Completed 420-run study

The final matrix covers four Python benchmarks, seven conditions, three repetitions, and five model configurations. It contains **336 Qwen2.5-Coder runs** and **84 local Gemma 4 26B-A4B runs**.

| Cohort | Validation protocol | Runs | Baseline alert observations | Cleared alerts | New alerts | Accepted patches |
|---|---|---:|---:|---:|---:|---:|
| Qwen2.5-Coder | Original Review-2 | 243 | 6,169 | 697 (11.3%) | 3 | 1,220 |
| Qwen2.5-Coder | Source-only follow-up | 93 | 2,315 | 139 (6.0%) | 4 | 180 |
| Local Gemma 4 26B-A4B | Source-only matrix | 84 | 2,121 | 1,373 (64.7%) | 41 | 1,528 |

The alert denominators count repeated observations across runs. The two Qwen subsets cover different combinations of conditions and subjects, so interpret each result within its protocol and settings.

Original Review-2 uses runtime tests and behavioural assertions where measured. The source-only protocol checks edited Python source and declared interfaces without running the application. Both protocols record CodeQL outcomes. Runtime and joint security outcomes remain unmeasured for source-only runs.

| Resource | Contents |
|---|---|
| [Study results and data dictionary](avr_pipeline/public_results/study420/RESULTS.md) | Results by model and condition, with interpretation and file descriptions |
| [One row per run](avr_pipeline/public_results/study420/run_results.csv) | All 420 settings, outcomes, validation protocols and configuration IDs |
| [Finding outcomes](avr_pipeline/public_results/study420/finding_outcomes.csv.gz) | 10,605 observations with CWE and per-finding outcomes |
| [Configuration records](avr_pipeline/public_results/study420/configurations.json) | Model and validation settings, policy and implementation hashes |
| [Dataset pins](avr_pipeline/public_results/study420/dataset_pins.json) | Source commits and baseline SARIF checksums |
| [Reproduction and verification](avr_pipeline/review_docs/STUDY_420.md) | Offline verification, analysis and source-only runner setup |

## Design

| Benchmark | Baseline CodeQL findings |
|---|---:|
| Synthetic Flask | 29 |
| PyGoat | 62 |
| VAmPI | 3 |
| flask-webgoat | 7 |

All 420 settings use the frozen Review-2 guidance library, compact finding context, and an 8,192-token reply cap. The models are Qwen2.5-Coder 0.5B, 1.5B, 3B and 7B at Q4_K_M, plus local Gemma 4 26B-A4B Instruct at QAT Q4_0.

| Condition | Prompt and validation policy |
|---|---|
| `A` | Guidance and examples, inline gates, up to three attempts |
| `B` | Guidance and examples removed, inline gates, up to three attempts |
| `no_guidance` | Examples retained, inline gates, up to three attempts |
| `no_examples` | Guidance retained, inline gates, up to three attempts |
| `C` | Full prompt, optional inline gates disabled, one attempt |
| `simple` | Reduced prompt, optional inline gates disabled, one attempt |
| `A_strict` | Settings from A plus blocking new runtime test failures in Review-2 or new source-check failures in the source-only protocol |

Patch acceptance and alert resolution are separate measurements. The scanner compares alert counts in rule, file and function groups. When only part of a duplicate group clears, the run-level total records the change and the affected individual finding identities remain indeterminate.

## Verify and analyse the results

From the repository root with Python 3.11 or later:

```bash
python tools/study420/verify_release.py
python tools/study420/analyze_results.py --output .review-study-analysis
```

Verification checks the file hashes, complete experiment grid, per-finding coverage, and agreement between run records and summaries. The second command recomputes matched CodeQL contrasts within each model and protocol. These commands run offline.

## Repository layout

| Path | Purpose |
|---|---|
| [avr_pipeline/review](avr_pipeline/review/) | Experiment planning, source-only repair, validation, and analysis |
| [avr_pipeline/llm](avr_pipeline/llm/) | Prompt construction, model adapters, patch application, and guidance |
| [tools/study420](tools/study420/) | Final data export, offline verification and analysis, and recorded local Gemma scripts |
| [avr_pipeline/public_results/study420](avr_pipeline/public_results/study420/) | Final 420-run export |
| [avr_pipeline/public_results/review2](avr_pipeline/public_results/review2/) | Frozen original Review-2 results, including the earlier hosted Gemma runs |
| [avr_pipeline/oracle_validation](avr_pipeline/oracle_validation/) | Separate agent-authored validation evidence |

The original Review-2 snapshot contains **314 of 420** planned runs under its original protocol, including 71 hosted Gemma runs. The final matrix above includes 243 original Qwen runs, 93 Qwen follow-ups, and 84 local Gemma runs. The hosted Gemma records and earlier OpenRouter experiments remain historical cohorts.

The public export contains measured outcomes and reproducibility metadata. Raw model replies, prompts, patch contents and machine logs are held in the local experiment archives. The [root Flask application](VULNERABLE_APP_README.md) is the deliberately vulnerable benchmark baseline.
