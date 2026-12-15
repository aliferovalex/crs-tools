## 1. Structure

- [x] 1.1 Separate verified input, change selection, proof and assembly in grouped addressed CFE preparation. The entry point now coordinates 20 lines instead of 114.
- [x] 1.2 Move frozen file and relative path checks below compilation and migrate callers. Within the serialization package, direct importers of partial compilation decreased from 45 to 16. Mutual import pairs decreased from 110 to 97.

## 2. Verification

- [x] 2.1 Check equivalence of grouped resource preparation and continued rejection of invalid input. Differential tests passed, including a submitted file modified after assembly.
- [x] 2.2 Verify frozen file behavior, measure dependency changes and run partial workflow checks. Passed 270 distinct local tests. In fresh processes the same CLI conflict validation loaded one additional module, down from 80.
- [x] 2.3 Refresh the module map and validate the specifications. The regenerated map passed its consistency check. Strict validation passed.
