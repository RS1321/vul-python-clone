# Review-2 repair-only supplement

The November 30 review-2 interim report records 314 of 420 completed cells. This supplement selects the other 106 identities from that exact status snapshot and gives them a separate protocol. The earlier status, results and checkpoints remain independent.

Both protocols use the pinned source revisions, baseline SARIF, model identifiers, conditions, compact context, review-2 library and 8192 reply token limit. The supplement runs the same CodeQL comparison and preserves the existing inline minimality and lint gates. Its regression check parses and compiles edited Python sources and compares declared function and method signatures and decorators with the baseline. The strict condition blocks new source check failures.

The supplement measures whether CodeQL findings disappear and whether selected source contracts change. The source check cannot establish runtime compatibility, security behavior or the original joint endpoint. Those fields remain unmeasured. Comparisons are descriptive for these 106 selected cells and must not be pooled into the original factorial estimates.

The GitHub Actions workflow first offers one full Qwen cell to verify the path on the hosted runner. The second batch covers the other 92 Qwen cells. It exports only the filtered outcome report for each cell. Local Gemma runs use the same source validation and keep their local checkpoints and worker logs within the supplement directory.
