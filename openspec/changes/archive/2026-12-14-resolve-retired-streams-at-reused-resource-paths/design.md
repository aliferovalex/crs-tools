## Context

Full CF and CFE already pair moved files by stable stream key. On the partial route the compound resource index rejects an otherwise valid target because the removed command still indexes its output. Addressed discovery rejects the same pair in its projected source index.

## Decisions

Use confirmed retirement, source stream ownership, unique target binding and verified moves. Only a source output retired at a path claimed by another verified stream loses its place in the projected index. Retain the source bytes for the review. Reuse common file comparison rules for complete, addressed and partial reviews. Physical deletion must never include a live target. Verify both compilation and replay and check that inactive competing edits still fail.

## Risks

An omitted file alone is insufficient to infer retirement. Reject ambiguous source claims and missing stream evidence. Preserve unmatched source and target safeguards.

An unsubmitted path requires the existing frozen move proof. Resolve it only when the target routes select one surviving stream with a supported source entry and a known output at the previous path. Reuse normal companion restoration and verify the submitted snapshot again on replay.
