## 1. Preparation

- [x] 1.1 Reuse the attribute compiler for the confirmed presentation properties of an adopted field.
- [x] 1.2 Verify the complete field and table declarations, retaining all other native values.

## 2. Verification

- [x] 2.1 Complete XML and native target preparation matched the Designer table witness. Designer 8.5.1.1529 applied the compiled CFE on a matching local basis and exported the expected declaration. Clearing all five values also reproduced the original native table.
- [x] 2.2 The combined change of the table and field produced one table record. Designer rejected the changed controlled ReadOnly value and XML preparation rejected the same edit.
- [x] 2.3 Updated coverage and the module map. Eight focused tests and strict OpenSpec validation passed.
