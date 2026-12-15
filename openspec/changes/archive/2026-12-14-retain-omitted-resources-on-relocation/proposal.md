## Why

Sparse CF preparation can recover unchanged modules and forms across a rename, but requesting just the owner's rename still demands every file of other unchanged resources. A missing help attachment blocks preparation even when the entire help resource is absent and available in the verified baseline.

## What Changes

- Reuse the verified relocation map for complete, unsubmitted resources whose native ownership and representation stay fixed.
- Keep explicit edits, removals and ambiguous partial input on their existing paths.
- Verify equivalence with a full submission, replay and promotion.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Preserve omitted whole resources at their new paths.

## Impact

Local sparse CF input discovery and tests. No changes to the protocol, full CFE input requirements or public commands.
