## ADDED Requirements

### Requirement: Prepare verified local extension container changes

CRS SHALL prepare local extension changes from a verified CFE and a complete XML tree through ibcmd-rs. The resulting CFE SHALL preserve the extension root identity and its configuration storage format. The result SHALL be published as a new file only after validating the native manifest and the complete reverse XML export.

#### Scenario: An accepted form or module change

- **WHEN** ibcmd-rs accepts a complete edited extension XML tree
- **THEN** CRS verifies the SHA-1 of all packed records against configinfo
- **AND** verifies the complete reverse export against the requested target
- **AND** reports added, removed and changed packed records, current outputs for added or changed records, and input fingerprints

#### Scenario: A damaged or incompatible extension image

- **WHEN** configinfo disagrees with the container, an input changes during preparation or the compiler output differs from the target
- **THEN** CRS refuses the preparation before publishing a new CFE

#### Scenario: An existing result path

- **WHEN** the destination already exists or becomes occupied during preparation
- **THEN** CRS retains that file and refuses publication
