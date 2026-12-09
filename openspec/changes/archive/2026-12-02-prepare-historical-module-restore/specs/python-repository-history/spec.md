## ADDED Requirements

### Requirement: Prepare restoring an existing module from history

The CLI and MCP SHALL prepare a local module change from a historical repository version for an existing object UUID and a supported standalone Module route. They SHALL resolve the object descriptor as of the selected version and read its selected stream. The preparation SHALL use the normal module compiler, preserve the current object body and other streams, and provide a diff plus the selected repository version number and UUID and source BSL SHA-256.

#### Scenario: Restore historical text

- **WHEN** a caller supplies a committed version in which an existing object's module was readable
- **THEN** the local packet contains the historical BSL text using the current object descriptor as its basis
- **AND** applying that packet still requires a separate approved commit plan

#### Scenario: Module unavailable or identical

- **WHEN** the historical source or current module is unavailable
- **THEN** no packet is published
- **AND WHEN** the historical text matches the current text
- **THEN** the diff is empty and no packet is produced

#### Scenario: Preparation does not write to the repository

- **WHEN** the tool prepares a restore or rejects an input
- **THEN** it sends no capture, commit or history mutation requests
