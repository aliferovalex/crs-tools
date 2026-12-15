## 1. Adopted role registration

- [x] Obtain native before and after cases and confirm the registration and rights states.
- [x] Reuse the root lifecycle and structured rights verifier for adoption and removal.
- [x] Reuse resource verification when the rights stream is added or removed on an existing role.
- [x] Verify packages, plans, conflict handling and existing role cases locally.

Designer 8.5.1.1529 supplied the native fixtures. Local prepare and plan verified registration with and without a rights stream, removal, and both directions of the stream inventory change on an existing role. The checks confirmed the native registration, exact body and stream, retained references, and removal of the rights link. A retained incoming reference and a hidden rights change were rejected.

63 targeted tests and all three module map checks passed.
