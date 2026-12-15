## 1. Evidence
- [x] 1.1 Reproduce the missing declarations and compare the temporary compiler representation against a complete control.

## 2. Shared implementation
- [x] 2.1 Stage stored selectors consistently in addressed and partial preparation. Both produced the same form body and layout bytes as the readable control.
- [x] 2.2 Verify binding, dependency additions and removals against both snapshots. Four weak owners were added and removed while the parent retained its strong link.
- [x] 2.3 Exercise controls and negative cases, update coverage and validate the specification. A stale role blocked preparation. The 53 CF and 14 CFE tests passed, including a further targeted rerun of 24 CF tests after sharing native registration lookup. Five module map checks passed.
