## ADDED Requirements

### Requirement: Bind extension file changes to a verified repository version archive

Local extension preparation SHALL optionally bind the source CFE to a complete repository version archive before compilation. It SHALL verify the extension root, record names and packed content for the entire source. Its report SHALL include owner and original versions of existing native records affected by the CFE delta.

#### Scenario: The revision 6 archive represents the source CFE

- **WHEN** a complete archive and the source CFE agree for every native record
- **THEN** the report associates changed or removed records with their source object and versions
- **AND** versions use their complete wire values

#### Scenario: The archive and CFE disagree

- **WHEN** the root, ownership, record inventory or content differs
- **THEN** preparation refuses to publish a CFE with that binding
