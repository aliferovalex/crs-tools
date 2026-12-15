## 1. Shared projection

- [x] 1.1 Reproduced silent acceptance of duplicate request rows. Compared the fields emitted for both configuration kinds and identified the independent numeric history counters.
- [x] 1.2 Shared descriptor checks and derived the plan and partial baseline effect from verified inputs. Live checks remain independent.

## 2. Regression

- [x] 2.1 Inconsistent source, request and plan fields failed locally before opening a connection or consuming a new attempt. Verified contextual records, graph-only forms, request-only languages and a mixed creation and removal.
- [x] 2.2 Passed 216 distinct local tests across prepared artifacts, loopback execution, recovery, complete and partial preparation, cache, extensions and module map. Verified the documentation, regenerated the module map and ran strict validation.
