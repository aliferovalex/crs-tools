## Context

The local extension experiment with the stock compiler produced zero, one and two changed resource streams. The two-stream review listed only declarations and the root. The pure rename review incorrectly attributed schema replacements to both references.

## Goals / Non-Goals

Reuse verified path pairs without guessing ownership from matching content. Preserve existing behavior for unmoved files, binary safety and diff limits. Do not introduce a new native resource writer.

## Decisions

For CF use per-UUID paths already derived by complete planning. For CFE use the projection checked against the source inventory, including inherited paths. Pair old and new names in one hop using the shared review helper. Show a rename row with its previous path and a flag indicating whether the content changed. An omitted old member and an incoming file can share a path and require separate evidence. Keep digests tied to the exact full diff and avoid re-reading unchanged payloads.

## Risks / Trade-offs

The new rename action is visible to report consumers. Reject a map with missing sources or duplicate destinations. Keep opaque attachments out of textual previews. Verify direct CLI and the local CFE packet plan, including stream identities and content hashes.
