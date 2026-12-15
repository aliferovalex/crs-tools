## 1. Recovery

- [x] 1.1 Add measured property-group recovery through existing strict CFE reverse export.
- [x] 1.2 Verify the nested field structure, original bindings and whole compiler output.

## 2. Verification

- [x] 2.1 The recovered complete declaration matched Designer 8.5.1.1529. Adding an unknown field state stopped recovery.
- [x] 2.2 Prepared and planned a comment change from a CFE saved by Designer. The state pairs were equivalent in a different order. The packet contained only the table body. Six focused tests passed with ibcmd-rs 0.9.0.
- [x] 2.3 Updated coverage and the module map. Strict OpenSpec validation passed.
