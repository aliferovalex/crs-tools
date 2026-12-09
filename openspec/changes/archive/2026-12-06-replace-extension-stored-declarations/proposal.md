## Why

ibcmd-rs 0.9.0 rejects a whole CFE tree when the UUID of an own common module or nested template changes at the same name. The existing verified projection for same-name form replacement enables this pattern without retaining the retired UUID.

## What Changes

- Select replacements from the supported stored CFE declaration inventory by class, owner UUID and local name.
- Reuse the temporary compiler alias and the ordinary stored object lifecycle.
- Verify removal, creation, native registration and incoming links in the local packet.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Replace an own stored CFE declaration at the same name.
