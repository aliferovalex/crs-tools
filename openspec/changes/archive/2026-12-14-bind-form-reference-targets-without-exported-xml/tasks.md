## 1. Referenced field owners

- [x] 1.1 Reproduce the missing linked declaration and compare compiler-only registration with full input.
- [x] 1.2 Supply scoped field declarations for compilation and prove linked native fields and versions on each side.
- [x] 1.3 Compare packets, exercise invalid proofs and run regressions.
- [x] 1.4 Update coverage and module contracts and validate the specification.

## Local results

Stable ibcmd-rs 0.9.0 produced matching form bodies and streams for five consecutive
layouts with full, addressed and partial inputs. Only the form was requested for
writing. Both owners retained their content. The last switch to a reference value
removed the strong form link. Mismatched native paths, changed owner versions,
wrong reference TypeId and missing registration were rejected. No server writes.
