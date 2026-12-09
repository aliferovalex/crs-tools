## Why

Native root edits can rebind a default role to a same-name replacement and verify independently received assignments. Preparing an intentional assignment change still requires the complete configuration declaration. The root declaration can be unavailable even when the roles and native property are fully verifiable.

## What Changes

- Extend Configuration.Children.json with an optional ordered default role edit and expose its source UUIDs with the CLI and MCP root collections query.
- Prepare additions, removals, ordering, and clearing independently of unrelated configuration properties. Allow the same packet to create or remove registered roles.
- Preserve the authenticated bytes outside the changed root fields and keep temporary role declarations out of the packet.

## Capabilities

### Modified Capabilities

- `partial-xml-change-planning`: prepare explicit default role assignments without Configuration.xml.
