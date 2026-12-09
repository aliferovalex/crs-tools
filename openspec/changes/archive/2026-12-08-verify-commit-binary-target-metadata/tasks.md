## 1. Inspection

- [x] Reproduce inconsistent binary target metadata passing the existing local boundary.
- [x] Reuse stable metadata proof verification and bind target descriptors to packet headers.

## 2. Verification

- [x] Check field-specific failures before repository access and preserve legacy proof behavior. Local packets from addressed, complete and partial preparation and two CFE scenarios pass the new verification.
- [x] Run preparation and inspection regressions and strict OpenSpec validation. All 31 focused Python tests and the two extension integration cases passed. The preparation suite's single timed-out bridge case passed in isolation.
