## ADDED Requirements

### Requirement: Compose retained flowchart picture references with other CFE edits

An existing verified common picture reference in a retained CFE flowchart SHALL NOT prevent preparation of other complete CFE XML changes. CRS SHALL restore real UUIDs after compilation and preserve the original packed flowchart record whenever its native content is unchanged.

#### Scenario: An unrelated module changes

- **WHEN** a module is edited and a retained flowchart already references a common picture
- **THEN** the packet contains the module change without a new flowchart version or changed picture dependency

#### Scenario: An existing picture is removed together with its reference

- **WHEN** a complete edit removes a picture and clears its last flowchart reference
- **THEN** the packet removes the picture and its resource and writes the changed flowchart and dependencies

#### Scenario: A picture is renamed under the same UUID

- **WHEN** an edit renames a picture under the same UUID and updates its XML reference
- **THEN** the resulting flowchart exports the new name and retains its unchanged native stream and dependency UUID

#### Scenario: A picture is replaced under the same name

- **WHEN** a picture is removed and a registered picture with the same name and a new UUID replaces it
- **THEN** the flowchart keeps its readable reference and the packet replaces its native reference and dependency with the new UUID
