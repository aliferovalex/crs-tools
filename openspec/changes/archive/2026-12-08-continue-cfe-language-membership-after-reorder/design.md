## Evidence

In the recorded test repository, a successful placement changed the language order in the CFE root. The retained language kept the original descriptor position and content version. The next package therefore cannot assume that the repository descriptor position equals the root order.

## Decision

Derive the target position from the verified root registration. During membership edits, explicitly request retained languages whose effective position changes or whose descriptor is stale. Reuse the requested-only mechanism when their content and relations remain unchanged. Existing creation, deletion and reference verification remain responsible for the changed membership. The native root body is still checked for the exact target order; descriptor order can differ for retained rows.

## Verification

Prepare a membership change from a source snapshot that contains a stale retained descriptor after a reorder. Verify the written and removed records, retained versions and target root order. Verify existing reorder and language lifecycle behavior on the same local route.
