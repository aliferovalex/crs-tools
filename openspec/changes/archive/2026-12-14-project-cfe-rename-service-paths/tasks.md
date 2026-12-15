## 1. Share rename projection

- [x] 1.1 Found stale service paths in five prepared extension packets with populated revision 6 descriptors.
- [x] 1.2 Shared the original-name and owner projection across CF and CFE. Kept the archive unchanged and restored the projected name and path together after stream assembly.
- [x] 1.3 Verified the five control packets. All eight written paths matched the final graph, including a new form of a renamed owner. The unchanged form remained outside the write and capture sets.

## 2. Regression

- [x] 2.1 Passed 15 offline CFE scenarios and 168 regression tests covering full and partial CF preparation, empty and ambiguous paths, packet construction and preflight checks. Replaced incomplete test headers with complete revision 5 fixtures and supplied the platform for compiler tests.
- [x] 2.2 Refreshed the coverage document, contracts and generated map. All five map tests and strict OpenSpec checks passed. No live repository write was performed.
