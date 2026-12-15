## 1. Evidence
- [x] 1.1 Compare native section and row identities and reproduce both target and original input failures.
## 2. Implementation
- [x] 2.1 Share native type lookup and source discovery across supported owners.
- [x] 2.2 Verify addition, retention and last-use removal and negative controls.
- [x] 2.3 Check neighboring behavior and record measured coverage.

The two selections covered 145 distinct tests, including eight extension cases. One stale diagnostic assertion was updated and its complete scenario passed on rerun. Three optional exchange plan cases passed with the stable compiler explicitly selected. Five module map checks passed. Verification was local only.

## Evidence
The two preparation routes emitted just the common form. The body and layout matched the control with the catalog declaration. After local promotion the owner remained linked for a row-only reference, then disappeared after last-use removal. Both generated value identifiers were rejected when supplied as type evidence. Native identity checks covered 30 snapshots of ten owner classes. A separate control with a field path failed when the compiler had only the owner type ID, so field access still requires independent proof.
