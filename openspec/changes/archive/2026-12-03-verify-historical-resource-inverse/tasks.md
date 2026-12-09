## 1. Verify and restore changed historical resources

- [x] 1.1 Resolve native compiler context from each pinned snapshot.
- [x] 1.2 Reuse the addressed inverse verifier before returning complete resource XML.
- [x] 1.3 Verify changed predefined data and mixed resources, and reject a lossy inverse.

Verified with ibcmd-rs 0.7.0. A native packet restores changed predefined
values and removes later Help in the same object. Dropping an original
description from the scoped XML is rejected. Role rights are restored to a
catalog while the current rights name a common form. The two compiler
closures contain the corresponding endpoint declarations. The verified
unchanged fallback remains covered. Seventy-one targeted tests passed.
