## 1. Preserve form value identities

- [x] 1.1 Resolve historical managed form reference context.
- [x] 1.2 Enforce identity checks for whole Form.xml and verify joint restoration.
- [x] 1.3 Run related history, form and packet tests.

Verified 78 related tests and 3 module-map tests. On ibcmd-rs 0.7.0 the
single-form restore rejected the reused name, and the joint packet restored
the typed value without changing the separate literal. Designer 8.5.1.1529
loaded the reconstructed CF into a temporary file base and exported the same
qualified value, historical item UUID and literal string.
