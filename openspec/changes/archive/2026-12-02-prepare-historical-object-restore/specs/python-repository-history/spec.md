## ADDED Requirements

### Requirement: Prepare restoring an existing object from history

The CLI and MCP SHALL prepare a local addressed restore using the verified XML/BSL export of a single existing object at a selected committed version. The review SHALL identify the source version and files. Any later placement SHALL use a separate approved commit plan.

#### Scenario: Restore XML and associated files

- **WHEN** the current and historical object have the same location, stored children and readable file inventory
- **THEN** the compiler receives the whole historical files owned by the selected object
- **AND** preparation returns a diff against the current object and a packet that changes only that object's contents

#### Scenario: No difference

- **WHEN** the historical files match the current files
- **THEN** the local diff is empty and no packet is published

#### Scenario: Unsupported or unsafe restore

- **WHEN** the object is absent, its readable export cannot be verified, the historical location or inventory differs, or the compiler requires a change to another object
- **THEN** preparation fails without publishing a packet

#### Scenario: Repository unchanged during preparation

- **WHEN** the operation prepares or rejects a restore
- **THEN** it sends no capture, commit or history mutation requests
