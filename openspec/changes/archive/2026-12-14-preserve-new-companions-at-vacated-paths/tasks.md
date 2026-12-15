## 1. Preparation and verification

- [x] 1.1 Isolate the mismatched file inventory in a swap with different companion names.
- [x] 1.2 Preserve proven new members during replay and use their target identity for stream selection and review.
- [x] 1.3 Check packets, local promotion, unchanged versions, invalid inputs and adjacent regressions. Update documentation and validate specifications.

## Evidence

The original review listed a new schema in its stream but omitted its bytes from the submitted files. Restoring the verified binding made replay succeed. Local tests with compiler 0.9.0 covered pure moves, one changed bundle with identical or distinct destination bytes and simultaneous replacements. A pure move requested no external snapshots. One replacement requested one and preserved the other version. Two replacements requested both. The projected inventory now agrees with the received export and the next plan is empty.

The strict proposal check, 108 focused tests, 41 adjacent tests, a six-test promotion recheck, five module map checks and the whitespace check passed. All repository effects were simulated locally.
