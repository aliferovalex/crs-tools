## Why

The addressed BSL-only route resolves independently stored owner paths.
An inline command is declared inside its containing object's native body, so
its existing module cannot yet participate without submitting owner XML.

## What Changes

- Accept the existing canonical inline command module path in BSL-only groups.
- Verify the command name, feature UUID, and stream registration in the pinned
  owner's native state.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: addressed preparation of whole inline command BSL.
