## ADDED Requirements

### Requirement: Prepare restoring an explicit object selection from history

The CLI and MCP SHALL prepare whole verified historical files for a selection of
at least two distinct object UUIDs from one committed version against a single
current repository head. The operation SHALL preserve each selected object's
identity, stored child membership and file inventory, and require a separate
approved commit plan for any placement.

#### Scenario: Compile related historical changes together

- **WHEN** a caller selects existing objects whose historical files are compatible together
- **THEN** CRS compiles their combined files and produces one local diff and at most one packet
- **AND** the review identifies the historical version number and UUID and every selected object's historical version and file hashes
- **AND** the packet only changes selected objects with differences

#### Scenario: Reject an incompatible or stale selection

- **WHEN** an object is missing at an endpoint, its identity, stored children or file inventory cannot be preserved, its export is unavailable, the repository head moves, or compilation requires a change outside the selection
- **THEN** CRS reports a conflict without publishing a packet

#### Scenario: Already restored

- **WHEN** all selected files already match their current state
- **THEN** CRS returns an empty diff without a packet

#### Scenario: Prepare only

- **WHEN** CRS prepares or rejects the selection
- **THEN** it sends no capture, commit or history mutation requests
