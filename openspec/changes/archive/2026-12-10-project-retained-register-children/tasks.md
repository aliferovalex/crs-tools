## Tasks

- [x] Verify the native before and after CFE and reproduce the whole-bootstrap rejection.
- [x] Project unchanged named child registrations for scoped compilation.
- [x] Verify both directions at packet level and in Designer, including retained child identities and streams.
- [x] Run adjacent regressions and synchronize the specifications.

## Result

The four register families retained their local managed forms when adding and removing inherited inline fields. Both packets changed only the four register bodies and preserved the original form UUIDs, packed records and streams. A different UUID under the same form name prevents projection of its registration.

A combined layout edit added one form stream to the packet. The other forms and all form registrations were preserved. Designer 8.5.1.1529 applied both field changes and the combined edit in an isolated database, and its export matched the expected XML.

Six preparation regressions and four module-map and MCP catalogue checks passed.
