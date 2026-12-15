## 1. Bind command modules across occupied paths

- [x] 1.1 Reproduce an exchange with zero, one and two module edits and compare with existing CF behavior.
- [x] 1.2 Reuse verified stream moves for compilation, native delta and human review.
- [x] 1.3 Verify packet streams, capture scope, review and rejection of mismatches. Document local coverage and validate.

## Verification

Local checks with ibcmd-rs 0.9.0 covered 21 extension preparation tests, 23 container and repository binding tests, 13 full and partial configuration tests and 5 module map tests. The negative control originally omitted the changed owner and triggered an earlier consistency check. The corrected fixture passed all three negative cases.

Reverse export matched both target modules. The simulated plan captured only the catalog. Packet stream bytes and versions matched zero, one and two edits under the original UUIDs. No live repository was modified.
