## 1. Implementation

- [x] 1.1 Connect native CFE refresh to the read-only CLI and the existing addressed readers.
- [x] 1.2 Verify borrowed packed records, build the target CFE, and publish it only after the consistency checks.

## 2. Verification

- [x] 2.1 Verify cache hits, changed streams, target body reads, incompatible storage formats and stale target rejection.
- [x] 2.2 Run the CLI on the isolated revision 6 repository. Verify the stream selections, compare native content, load the output in a disposable information base and validate OpenSpec.
