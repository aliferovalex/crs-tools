## Tasks

- [x] Reproduce first-adoption failures and match the neutral projections to native samples.
- [x] Reuse first-adoption compilation and Type state verification for both owners.
- [x] Verify first adoption with inherited and extended types and mismatched provider controls.
- [x] Verify prepared CFE in Designer and run adjacent regressions.

Verified both owners with inherited and extended types from complete XML.
The prepared bodies matched the native samples, and the plans captured
only the configuration root. The tests confirmed checked Type matching,
rejected a different checked type or DataSeparation control, and checked
the generated reference TypeId.

The first package with both inherited types passed Designer 8.5.1.1529
in a file infobase. Designer rejected the reference addition when the
main common attribute retained an unlimited string. With a bounded
string it accepted both reference additions and exported the expected
whole declarations. The prepared CFE records matched those verified by
Designer. All 66 focused and adjacent tests passed.
