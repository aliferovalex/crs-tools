## 1. Preparation

- [x] 1.1 Share verification of compiler name projections between full and addressed preparation.
- [x] 1.2 Separate name-only file differences from native writes and expose the actual owners and the retained references in review.

## 2. Verification

- [x] 2.1 Compare addressed packets with full extension builds and verify captures, mixed edits and rejected mismatches. Three name-only cases retained the consumer. Mixed edits required both owners. Bad evidence and missing writes were rejected.
- [x] 2.2 Verify related paths and update guidance, the module map and specifications. Passed 77 local resource and related tests, 11 full preparation tests, module map verification and strict OpenSpec validation.
