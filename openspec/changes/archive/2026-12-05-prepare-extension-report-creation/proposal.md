## Why

ibcmd-rs compiles a new own report together with both BSL modules and a common form referring to its generated type. CRS currently rejects creation of the report.

## What Changes

- Accept a verified own report at the extension root with its generated type identities and module streams.
- Allow the report and a new common form referring to its type in one packet.

### Modified Capabilities

- `partial-xml-change-planning`
