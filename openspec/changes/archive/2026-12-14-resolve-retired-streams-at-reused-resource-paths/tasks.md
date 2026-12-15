## 1. Carry verified stream transitions through sparse preparation

- [x] 1.1 Reproduce rejection of an incoming move and inspect same-path replacement reviews in both routes.
- [x] 1.2 Resolve retired origins, emit logical changes, and preserve the working and frozen targets across local advancement.
- [x] 1.3 Publish logical actions consistently through CLI and MCP.
- [x] 1.4 Verify a retained module when both working copies are absent.
- [x] 1.5 Check nearby protections, document evidence and validate.

## Verification

Local runs passed 52 resource and lifecycle checks, 131 planning, CLI, MCP and review checks, 56 addressed and partial agent tests, and five module map checks. A focused rerun of 11 tests included the additional sparse-input case. No skips were reported.

The local compiler was ibcmd-rs 0.9.0. A simulated MCP call showed deletion plus rename for the same path. Packet inspection confirmed omission of the removed stream and an update only when the surviving module was edited. Local advancement retained the new path in the frozen snapshot and preserved working file selection. No live repository was modified.
