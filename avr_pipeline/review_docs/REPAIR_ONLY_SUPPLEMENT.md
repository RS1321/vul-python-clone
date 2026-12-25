# Review-2 source-only supplement

The original November 30 Review-2 snapshot records 314 of 420 completed cells under its original protocol. It remains frozen as historical evidence.

The final 420-run export uses all 243 original Review-2 Qwen runs, the 93 completed source-only Qwen follow-ups, and the full 84-run source-only local Gemma matrix. It reports each run under its own protocol. The 71 original hosted Gemma records remain part of the frozen snapshot.

The source-only protocol uses the same input pins, baseline SARIF, compact context, frozen library, reply cap, and CodeQL comparison. It compiles edited Python source and compares declared function and method signatures and decorators. The strict condition blocks new source-check failures. Runtime behaviour and the joint security endpoint are unmeasured.

See the [final results](../public_results/study420/RESULTS.md) and [reproduction guide](STUDY_420.md).
