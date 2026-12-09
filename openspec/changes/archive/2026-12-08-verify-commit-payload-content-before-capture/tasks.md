## 1. Implementation

- [x] Reproduce a body and stream proof mismatch escaping strict inspection.
- [x] Bind the native body and active streams to their plan hashes using the existing file-backed reader.

## 2. Verification

- [x] Verify incomplete and extra payload scope, exact diagnostics and retained stream compatibility.
- [x] Run local preparation and inspection regressions and strict OpenSpec validation. All 53 targeted tests passed. A native 8.3.27.2342 fixture also passed addressed, complete and partial preparation.
