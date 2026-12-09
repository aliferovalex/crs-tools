## Why

An incoming commit can change the default role list in a configuration whose root XML is unavailable. The partial refresh currently rejects the legitimate root body because it only verifies stored registration changes.

## What Changes

- Verify incoming DefaultRoles against authenticated source and received native snapshots and their root Role registrations.
- Advance the partial baseline when the exact root delta is explained by verified collections and default role fields. Record the observed assignments in the refresh proof.

## Capabilities

### Modified Capabilities

- `partial-xml-change-planning`: verify incoming native default role assignments when advancing a partial baseline.
