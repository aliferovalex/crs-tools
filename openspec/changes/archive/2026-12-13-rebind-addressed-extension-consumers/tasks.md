## 1. Preparation

- [x] 1.1 Resolve typed consumers from the pinned graph and include their validated records in the temporary scope.
- [x] 1.2 Verify derived streams and display the additional writes in review and packet metadata.

## 2. Verification

- [x] 2.1 Compare native output with full compilation and reject missing or extra changes. Verified UUID replacements and swaps, combined help and form updates, absent records, extra bytes, stale hashes and dangling references using ibcmd-rs 0.9.0.
- [x] 2.2 Verify adjacent paths and update documentation, the module map and specifications. Passed 86 local tests and 47 adjacent tests. The final focused run passed 24 cases including the additional mixed-stream comparison. Module map generation and verification passed.
