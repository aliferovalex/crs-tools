## Tasks

- [x] Reproduce the compiler rejection and confirm that the normally indented form compiles.
- [x] Reuse the structural XML staging without changing verification.
- [x] Compare the packet and verify that protected text and the source file are preserved.
- [x] Run adjacent regressions and synchronize the specifications.

## Result

The compiler rejected adjacent XML elements without the usual indentation in an edited managed form. Formatting the temporary input produced the same packed metadata as the normally indented XML in both a main configuration and a CFE. In the main configuration only the intended managed form stream changed. The CFE packet also combined the form edit with register changes and kept the submitted XML untouched.

The layout comparison preserved mixed text, explicitly preserved spaces and CDATA.

The XML, compiler backend and extension preparation suite passed all 91 tests.
