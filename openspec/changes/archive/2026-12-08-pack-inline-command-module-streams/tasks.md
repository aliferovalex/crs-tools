## 1. Native evidence and implementation

- [x] Compare two native command module streams on 8.3.27.2342 with the established standalone module profile.
- [x] Resolve inline command stream ownership in the shared revision 6 packer.

## 2. Verification

- [x] Verify packed bytes and versions when one of the owner's two commands is edited. Both XML baselines retain the owner body and the three sibling stream versions.
- [x] Run related local preparation regressions and strict OpenSpec validation. All 44 targeted tests passed, including addressed preparation through MCP against a local test server.
