## Context

A provider rename with stable identity can cause a textual change in a consumer. The compiler already projects names and records fingerprints for both the target and the equivalent source. The full planner replays and validates these transformations. The addressed planner currently compares the raw file delta directly to the native stream delta.

## Decisions

Recompute the original projection using the source CFE and exact compiler inputs and check its fingerprints. Compare the effective target to the source with the same typed names. Only remove a file from the write calculation when the whole file matches that comparison. Group remaining files by stream after that decision. Keep submitted files and their diff intact. Continue to require an exact native delta and verify source links and stream versions.

## Risks / Trade-offs

A changed attachment or another property in the same XML must still require its stream. A missing compiler write cannot prove that a change was automatic. Validate on independent full and addressed builds, including tampered comparison evidence and a second real edit.
