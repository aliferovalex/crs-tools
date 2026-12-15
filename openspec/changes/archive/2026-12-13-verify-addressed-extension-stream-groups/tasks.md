## 1. Preparation

- [x] 1.1 Reproduce whole versus projected differences using native extension fixtures.
- [x] 1.2 Share binding and stream checks with full extension preparation and verify old and new companion names.

## 2. Verification

- [x] 2.1 Compare native bytes, owner identities and active versions against full builds. Verify refusals and retained resources.
- [x] 2.2 Update coverage and the module map, run regressions and validate OpenSpec.

The local checks passed for 62 tests across three runs. The full WS lifecycle used a temporary source reconstructed from the native target by removing only the WS registration and its two records. Every retained payload was verified against the source before the test. An unrelated versioned seed and a different base with divergent root properties were unsuitable for that comparison. The projected 8.3.27.2342 build also matched the full build for two templates of one adopted catalog. No repository write was performed.
