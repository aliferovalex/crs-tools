## ADDED Requirements

### Requirement: Restore a historical stored subtree

The existing object restoration actions SHALL accept an explicit
`restore_children` option. When enabled, they SHALL prepare one local packet
for the whole historical stored subtree of each selected surviving root.

#### Scenario: Mixed historical restoration

- **WHEN** a selected root has later descendants, deleted historical
  descendants or changed surviving descendants
- **THEN** CRS restores the historical whole files, UUIDs and native collection order
- **AND** the review identifies the created and removed UUIDs and the exact changed collections
- **AND** the packet can combine restoration of names, when explicitly requested

#### Scenario: Reject scope or compatibility conflicts

- **WHEN** a root or a surviving descendant has changed parent or class,
  a historical-only UUID is active elsewhere, or a current-only UUID existed
  outside the selected historical branch
- **THEN** CRS rejects the preparation before publishing a packet
- **AND** existing checks for missing files, references and unverifiable native order still apply

#### Scenario: Prepare only

- **WHEN** subtree restoration prepares or rejects the changes
- **THEN** CRS issues no capture, commit or history mutation requests
- **AND** applying a prepared packet requires a separate approved commit plan

## MODIFIED Requirements

### Requirement: Prepare restoring an existing object from history

This default mode applies when `restore_names` and `restore_children` are false or omitted.

The CLI and MCP SHALL prepare a local addressed restore using the verified XML/BSL export of a single existing object at a selected committed version. The review SHALL identify the source version and files. Any later placement SHALL use a separate approved commit plan.

#### Scenario: Restore XML and associated files

- **WHEN** the current and historical object have the same location and stored children, and their whole owned file exports can be verified
- **THEN** the compiler receives the whole historical files owned by the selected object
- **AND** preparation returns a diff against the current object and a packet that changes only that object's contents, including verified file additions and removals

#### Scenario: No difference

- **WHEN** the historical files match the current files
- **THEN** the local diff is empty and no packet is published

#### Scenario: Unsupported or unsafe restore

- **WHEN** the object is absent, its readable export cannot be verified, the historical location differs, a file inventory change cannot be proven, or the compiler requires a change to another object
- **THEN** preparation fails without publishing a packet

#### Scenario: Repository unchanged during preparation

- **WHEN** the operation prepares or rejects a restore
- **THEN** it sends no capture, commit or history mutation requests

### Requirement: Prepare restoring an explicit object selection from history

This default mode applies when `restore_names` and `restore_children` are false or omitted.

The CLI and MCP SHALL prepare whole verified historical files for a selection of
at least two distinct object UUIDs from one committed version against a single
current repository head. The operation SHALL preserve each selected object's
identity and stored child membership and restore the historical file inventory.
Any placement SHALL use a separate approved commit plan.

#### Scenario: Compile related historical changes together

- **WHEN** a caller selects existing objects whose historical files are compatible together
- **THEN** CRS compiles their combined files and produces one local diff and at most one packet
- **AND** the review identifies the historical version number and UUID and every selected object's historical version and file hashes
- **AND** added and removed owned file paths are reported and verified against the resulting target
- **AND** the packet only changes selected objects with differences

#### Scenario: Reject an incompatible or stale selection

- **WHEN** an object is missing at an endpoint, its identity or stored children cannot be preserved, a file inventory change cannot be proven, its export is unavailable, the repository head moves, or compilation requires a change outside the selection
- **THEN** CRS reports a conflict without publishing a packet

#### Scenario: Already restored

- **WHEN** all selected files already match their current state
- **THEN** CRS returns an empty diff without a packet

#### Scenario: Prepare only

- **WHEN** CRS prepares or rejects the selection
- **THEN** it sends no capture, commit or history mutation requests
