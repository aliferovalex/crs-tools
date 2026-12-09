## 1. Restore the configuration root and its stored branches

- [x] 1.1 Resolve both native root collection trees for explicit restoration.
- [x] 1.2 Verify root files and mixed top-level changes in one addressed packet.
- [x] 1.3 Run native and history regressions.

Verified with 48 distinct tests and ibcmd-rs 0.7.0. On `lab`, MCP prepared
the entire root at version 13 and built a `changes.plan` without writes.
