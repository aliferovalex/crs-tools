## 1. Preparation

- [x] 1.1 Reuse first-adoption projection for a registered integration service and its inherited channel rows.
- [x] 1.2 Verify the complete target and preserve existing repository graph restrictions.

## 2. Verification

- [x] 2.1 The service body matched the native witness, with the same channel order and two verified bindings. The plan captured only the root. Missing service and channel suppliers were rejected.
- [x] 2.2 Designer 8.5.1.1529 applied the compiled CFE to an isolated file infobase and exported the same declaration. Eight focused tests passed with ibcmd-rs 0.9.0.
- [x] 2.3 Coverage was updated and strict OpenSpec validation passed.
