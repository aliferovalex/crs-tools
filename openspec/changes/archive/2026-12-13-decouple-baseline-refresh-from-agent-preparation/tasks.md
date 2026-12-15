## 1. Shared service

- [x] 1.1 Preserved the binding check, existing-cache delta selection, initial download and receipt-selected directory.
- [x] 1.2 Shared workspace initialization through the baseline layer. Native export and commit completion no longer import agent preparation.

## 2. Verification

- [x] 2.1 Passed 155 targeted checks including reuse, first export, delta failure without full download, synchronization and receipt advancement. Confirmed missing compiler configuration stops before download.
- [x] 2.2 Passed four MCP checks and five module map tests. Verified the generated map and strict specifications. Shared one source analysis across the map tests.
