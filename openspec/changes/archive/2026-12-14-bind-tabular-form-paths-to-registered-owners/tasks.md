## 1. Tabular paths

- [x] 1.1 Reproduce the incomplete-owner failure and identify the section and column components in a full-input control.
- [x] 1.2 Generalize direct field context and compiler staging to verified tabular paths.
- [x] 1.2a Reuse native path resolution for standalone fields, row indices and aggregates confirmed by full-input controls. All eight standalone catalog examples matched in both routes.
- [x] 1.3 Compare addressed and partial form packets with full controls and check rejection and regression cases. Initial regression runs passed 152 and 69 tests. After generalizing index and aggregate handling, all three multi-stage field tests and 24 related tests passed without skips on ibcmd-rs 0.9.0.
- [x] 1.4 Update coverage and module contracts and validate the specification. Strict change validation, five map tests, regeneration check and Git whitespace checks passed.
