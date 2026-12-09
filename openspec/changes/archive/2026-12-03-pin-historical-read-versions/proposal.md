## Why

Object history and descriptor comparisons read revisions by number. If history is replaced while a read is in progress, those requests can combine data from different revision identities. An operator exporting a CF can also have selected a number before its identity changed.

## What Changes

- Confirm the version identities used by object history and comparisons before returning the result.
- Return the observed UUIDs for histories and comparisons that previously returned only version numbers.
- Allow CF export to require a previously selected version UUID, and confirm the archive's version is still present before publishing the local file.

## Capabilities

### Modified Capabilities

- `python-repository-history`: stable historical inspection in the Python CLI and MCP.
- `native-version-file-transfer`: historical CF export with an optional expected UUID and a final identity check.
