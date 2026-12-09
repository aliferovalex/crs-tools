## Why

ibcmd-rs can compile a role that grants a right on a WebService operation. After a UUID-preserving rename, a role edit still submitted under the former XML path fails to resolve that operation.

## What Changes

- Update retained operation selectors in whole Rights.xml from verified native UUIDs.
- Preserve the native rights stream when the effective rights stay unchanged.
- Verify complete, stored partial and addressed preparation in Python.

## Capabilities

### Modified Capabilities

- `complete-xml-change-planning`
- `partial-xml-change-planning`
- `python-local-preparation`

## Impact

Python role reference projection and the verified WebService operation reader.
