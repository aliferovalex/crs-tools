## 1. Preparation

- [x] Confirm that the recorded server snapshot preserves a retained language's original descriptor position after a reorder.
- [x] Reproduce a subsequent membership change and reuse the root registration for its requested language positions.

## 2. Verification

- [x] Check the requested language, packet contents, target root order and readback verification.
- [x] Run adjacent language regressions and strict OpenSpec validation. All six targeted cases passed, including replacement with a stale descriptor, earlier reorder variants, creation and removal.
