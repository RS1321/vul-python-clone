# AVR 420 results

The final export contains one run for each combination of five model configurations, four subjects, seven conditions and three repetitions. Four Qwen variants contribute 336 settings, and local Gemma contributes 84.

| Model | Protocol | Runs | Baseline alert observations | Cleared alerts | New alerts | Accepted patches |
|---|---|---:|---:|---:|---:|---:|
| Qwen2.5-Coder 0.5B | Original Review-2 | 84 | 2,121 | 45 | 2 | 458 |
| Qwen2.5-Coder 1.5B | Original Review-2 | 84 | 2,121 | 457 | 1 | 554 |
| Qwen2.5-Coder 3B | Original Review-2 | 40 | 912 | 191 | 0 | 202 |
| Qwen2.5-Coder 3B | Source-only | 44 | 1,209 | 137 | 4 | 175 |
| Qwen2.5-Coder 7B | Original Review-2 | 35 | 1,015 | 4 | 0 | 6 |
| Qwen2.5-Coder 7B | Source-only | 49 | 1,106 | 2 | 0 | 5 |
| Local Gemma 4 26B-A4B | Source-only | 84 | 2,121 | 1,373 | 41 | 1,528 |

The source-only Qwen follow-up selects the 93 Qwen settings without completed original Review-2 records. The local Gemma source-only study covers its entire 84-run grid. Original Qwen records contain 595 joint successes among 6,165 determinate finding outcomes, with 4 indeterminate out of 6,169 observations. The archived hosted Gemma records remain in the [original Review-2 publication](../review2/RESULTS.md).

## Files

| File | Contents |
|---|---|
| [run_results.csv](run_results.csv) | One row per run. The `evidence` column identifies the source report. |
| [finding_outcomes.csv.gz](finding_outcomes.csv.gz) | One row per finding observation. A dataset-scoped pseudonymous `finding_key` supports matched comparisons. |
| [summary_by_model.csv](summary_by_model.csv) | Counts grouped by model and protocol. |
| [summary_by_condition.csv](summary_by_condition.csv) | Counts grouped by model, protocol, dataset and condition. |
| [configurations.json](configurations.json) | As-run settings keyed by the `configuration` column in the run table. |
| [dataset_pins.json](dataset_pins.json) | Source revision, baseline checksum and baseline finding count per subject. |
| [matched_comparisons.csv.gz](matched_comparisons.csv.gz) | Within-model and within-protocol matched finding comparisons. |
| [repeat_effects.csv](repeat_effects.csv) | Mean matched risk differences and whole-repetition intervals where three matched repetitions exist. |
| [codeql-resolution.png](codeql-resolution.png) | Alert resolution rates by model and validation protocol. |
| [manifest.json](manifest.json) and [analysis_manifest.json](analysis_manifest.json) | Counts and checksums. |

`baseline` is the number of baseline CodeQL alerts. `resolved` counts baseline alerts absent from the final scanner comparison. `new` counts new CodeQL alerts. `accepted` counts patches retained by the runner.

For original Review-2, `regressions` and `old_behavior` distinguish new failures classified as regressions from failures of tests asserting pre-repair behaviour. Behavioural status is the suite result. The joint outcome requires a cleared alert, zero new alerts, no new failures classified as regressions, and passing behavioural assertions. `joint_assessed` counts determinate outcomes. Source-only `static_check` records the batch source check. Blank fields indicate unavailable, indeterminate or inapplicable measurements.

Matched statistics compare findings on the same subject, model, validation protocol and repetition. Findings whose identities are ambiguous after the CodeQL rescan are excluded from the matched test. Holm correction is applied within each model and protocol across the reported contrasts. A–C changes gating and the attempt limit together. Whole-repetition intervals with three repetitions are descriptive.

See the [reproduction guide](../../review_docs/STUDY_420.md) for offline verification and analysis.
