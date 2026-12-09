## Why

ibcmd-rs 0.7.0 rejects a whole CFE export when an embedded catalog command
keeps its UUID, changes its name and has a module. The failure names the new
BSL path. A local probe compiled the renamed command after omitting it in an
intermediate CFE. The final module record matched the original.

## What Changes

- Verify both BSL paths against the same command UUID and owning object.
- Preserve the module record for a name-only change and include it when the
  developer edits the BSL.
- Prove the result against the complete target XML export and the source
  repository graph.
