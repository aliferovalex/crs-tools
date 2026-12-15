## Tasks

- [x] Reproduce failed addressed export against saved native sources.
- [x] Use the verified scoped extension for XDTO declaration and resource reads.
- [x] Prepare an addressed schema addition and replacement from the same scope.
- [x] Verify preparation and adjacent template regressions, and update coverage.

Verified complete addressed reads with inherited and local schemas.
Declaration-only reads requested no schema contents. Native registration
was checked without downloading the complete graph.

Addressed addition and replacement produced only the selected XDTO record
and its schema stream. The stream version equaled the SHA-1 of the packed
bytes and the existing dependencies were retained. A simultaneous declaration
edit was rejected. The scoped CFE layout also passed the adjacent form and
template tests.

Designer 8.5.1.1529 reapplied the reconstructed extension in an isolated file
infobase. It accepted addition and, after synchronization of the main
configuration, a replacement adding a schema type. The exported schema and
retained service matched the intended files. The regression suite passed
79 tests, with the substantive replacement test also rerun separately.
