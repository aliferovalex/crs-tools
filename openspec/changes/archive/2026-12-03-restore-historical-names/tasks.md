## 1. Restore historical names

- [x] 1.1 Resolve historical identities and registration changes using addressed reads.
- [x] 1.2 Verify complete files, renamed paths and the exact affected scope.
- [x] 1.3 Expose the option through CLI and MCP and verify without repository writes.

Verified with stock ibcmd-rs 0.7.0 on native snapshots, including a catalog and
its untouched form, a relocated form and its historical BSL, a group that
includes the renamed ancestor, and a collision with a current registration.
The CLI and MCP schema and history regression suites also passed.
