## 1. Evidence
- [x] 1.1 Compare native reference type identity against the readable catalog declaration and compare compiled form bytes.
- [x] 1.2 Reproduce the remaining dependency rejection after successful compilation.

## 2. Binding
- [x] 2.1 Stage native type IDs for supported stationary owners and verify their provenance.
- [x] 2.2 Verify source and target dependencies on addressed and partial routes, including changes in link strength.
- [x] 2.3 Exercise controls and negative cases, check related extension behavior and update coverage.

## Verification
All 185 selected preparation tests passed with no skips. A composite attribute referencing three registered owners produced the same form bytes as the XML control in both routes. Removing the last strong reference left the command relation weak. The two compiler modes differed only in line breaks between fields in that case, with identical parsed values. Five module map checks passed.
