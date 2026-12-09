## MODIFIED Requirements

### Requirement: Prepare restoring an existing object from history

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

### Requirement: Return historical names of selected existing objects

The CLI and MCP SHALL accept an explicit name-restoration option for the
existing object restore actions. The option SHALL preserve all selected UUIDs
and their owners and use the whole chosen historic files.

#### Scenario: Restore a former name and the object's content

- **WHEN** a caller selects an existing object whose historical local name
  differs, its class and owner match, and its historical and current owned files can be verified
- **THEN** CRS prepares the rename and content in the same local packet, including verified file additions and removals
- **AND** an unselected surviving parent receives only the corresponding
  registration edit, while untouched descendants can carry verified
  qualified descriptor updates
- **AND** a top-level name change can use the native root registration plan

#### Scenario: Refuse unsafe restoration

- **WHEN** the current registration, source or target files cannot be
  verified, the new name is occupied, or another object's content must change
- **THEN** preparation fails without publishing a packet

#### Scenario: Prepare locally

- **WHEN** the operation prepares or rejects the restore
- **THEN** it sends no capture, commit or history mutation requests
