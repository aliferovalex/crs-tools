## MODIFIED Requirements

### Requirement: Bind extension file changes to a verified repository version archive

Local extension preparation SHALL optionally bind the source CFE to a complete repository version archive before compilation. It SHALL verify the extension root, ownership, record inventory and native content for the entire source. If packed bytes differ, it SHALL accept the record only when the complete inflated bytes are identical. Its report SHALL include owner and original versions of existing native records affected by the CFE delta.

#### Scenario: The revision 6 archive represents the source CFE

- **WHEN** a complete archive and the source CFE agree for every native record
- **THEN** the report associates changed or removed records with their source object and versions
- **AND** versions use their complete wire values

#### Scenario: A source record uses different compression

- **WHEN** a CFE record has a valid manifest hash and its packed bytes differ from the archive while its full inflated bytes match
- **THEN** the source remains bound and unchanged records retain their original repository versions
- **AND** only the actual target changes are placed in the packet

#### Scenario: The archive and CFE disagree

- **WHEN** the root, ownership, record inventory or inflated content differs
- **THEN** preparation refuses to publish a CFE with that binding
