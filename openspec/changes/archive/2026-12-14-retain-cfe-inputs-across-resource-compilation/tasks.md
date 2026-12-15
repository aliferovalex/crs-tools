## 1. Input consistency

- [x] 1.1 Recorded a duplicate source and archive binding and a target change accepted across a temporary donor handoff.
- [x] 1.2 Kept the same source, target and repository archive across all four generated donor paths. Temporary bases with independent XML still have their own checks.
- [x] 1.3 Rejected a changed XML target, a modified source with its timestamp and size preserved, and a valid replacement archive that matched the source but carried another descriptor. No output was published.

## 2. Regression

- [x] 2.1 Verified eight template cases on ibcmd-rs 0.9.0. Repository binding count dropped from 15 to 8. The seven generated donors retained their record deltas and packed record digests. Nearby inherited, renamed and retained declarations passed.
- [x] 2.2 Updated coverage and the generated module map. Passed 111 regression tests, eight distinct CFE integration tests and five map tests, plus strict OpenSpec validation.
