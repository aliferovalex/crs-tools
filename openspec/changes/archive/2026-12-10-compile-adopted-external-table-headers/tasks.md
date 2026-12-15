## 1. Preparation

- [x] 1.1 Feed header-only changes to the existing native overlay and verify every retained byte.
- [x] 1.2 Reuse the retained property projection to compile other edits and verify the complete target.

## 2. Verification

- [x] 2.1 The table body changed only in the common properties. The combined edit changed the table body and the module stream. Designer 8.5.1.1529 loaded the compiled extension in an isolated file infobase and exported the complete expected table declaration.
- [x] 2.2 Verify a change outside the supported header scope is rejected. An edited field property stopped preparation.
- [x] 2.3 Updated coverage and the module map. Eight focused tests and strict OpenSpec validation passed.
