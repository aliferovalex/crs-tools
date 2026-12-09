## 1. Restore absent optional native resources

- [x] 1.1 Resolve complete precisely owned removals from pinned snapshots.
- [x] 1.2 Reuse the addressed graph and verify the removal in the packet and diff.
- [x] 1.3 Run native regressions for removal and retained resources.

Verified with ibcmd-rs 0.7.0. Native packets remove Help with its binary
attachment, preserve all other stream versions, remove a later Help resource
during a name restore, and remove whole binary template data. The stale
resource version is rejected before publishing. Eighteen tests passed,
including history and ordinary addressed resource regressions.
