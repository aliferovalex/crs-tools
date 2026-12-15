## Tasks

- [x] Reproduce refusals and compare stock-compiled type patterns with Designer.
- [x] Reuse the type compiler and verified CFE projection for own common commands.
- [x] Verify packages, relations and retained module versions for the three operations.
- [x] Verify reverse export, run adjacent regressions and update coverage.

Verified addition and clearing from complete XML and compared them with the
native CFE route. Also changed the string length from 42 to 43 together
with the command comment. All three local plans selected only the command,
verified the generated enumeration type UUID, and retained its module
version. Clearing the parameter type removed the enumeration dependency.

Designer 8.5.1.1529 reapplied the three extensions reconstructed from
packet records in an isolated file infobase. Exported command declarations
and BSL matched the expected files. All 67 focused and adjacent tests passed.
