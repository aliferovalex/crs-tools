## Why

Stock ibcmd-rs 0.9.0 rejects a whole CFE tree when the UUID is retained and a common module, role or subsystem is renamed. CRS already verifies the native name and compiler projection when the renamed object owns forms. The same source identity, root registration and version rules apply to other own stored root objects.

## What Changes

- Select root declarations through the existing CFE lifecycle class inventory.
- Reuse the verified name projection and packet checks for own root objects with retained UUIDs.
- Verify independent streams and nested registrations with real compiler output and local packets.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Rename supported own stored CFE root declarations.
