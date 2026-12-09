## ADDED Requirements

### Requirement: Restore the absence of a whole optional resource

Object restoration SHALL remove a whole optional resource when the pinned
current and historical native descriptors and complete exports prove its
presence and absence, respectively, and the addressed resource route
supports removal. It SHALL preserve ordinary nonhistorical omission behavior.

#### Scenario: An optional resource was added after the historical version

- **WHEN** an existing selected object has a removable native stream absent
  at its historical endpoint and all its current files must disappear
- **THEN** the packet removes the stream from its original native owner
- **AND** the diff and review name the verified stream and each removed file
- **AND** unrelated streams retain their native versions and payloads

#### Scenario: Unproven or conflicting removal

- **WHEN** the current version, native ownership, complete resource file
  inventory or absence from the historical target cannot be confirmed
- **THEN** the restoration does not publish an unproven packet

#### Scenario: Prepare locally

- **WHEN** CRS prepares or rejects the historical removal
- **THEN** it sends no capture, commit or history mutation requests
