## Implementation

- [x] Verify inherited addressing assignments and dimensions against the main CF.
- [x] Compile and register adopted addressing attributes with the measured native inheritance layout.

## Verification

- [x] Compare the prepared packet against the Designer witness and verify rejection of invalid ownership.
- [x] Reapply the prepared extension in a local Designer database and verify the inherited properties.
- [x] Verify the existing adoption scenarios and synchronize the specifications.

## Result

The prepared packet retained the task and addressing attribute UUIDs, including the binding from the adopted attribute to the main attribute. Preparation rejected an assignment to an unregistered addressing attribute and a dimension outside the assigned information register.

Designer 8.5.1.1529 applied the output of ibcmd-rs 0.9.0. The task and process bodies survived the round trip, and the main addressing was preserved. The native body also matched Designer when adopting the task alone and inheriting its addressing without registering child attributes in the extension.

Ten preparation regressions and four module-map and MCP catalogue checks passed.
