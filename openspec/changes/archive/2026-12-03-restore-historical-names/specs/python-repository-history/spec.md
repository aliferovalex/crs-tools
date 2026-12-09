## ADDED Requirements

### Requirement: Return historical names of selected existing objects

The CLI and MCP SHALL accept an explicit name-restoration option for the
existing object restore actions. The option SHALL preserve all selected UUIDs
and their owners and use the whole chosen historic files.

#### Scenario: Restore a former name and the object's content

- **WHEN** a caller selects an existing object whose historical local name
  differs and its class, owner and relative readable file inventory match
- **THEN** CRS prepares the rename and content in the same local packet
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
