## ADDED Requirements

### Requirement: Preserve frozen owned command interface selectors after renames

CRS SHALL project renamed selectors in a verified owned command interface when that interface is compiled from the partial basis and has no working XML file.

#### Scenario: An inline command rename accompanies a subsystem edit

- **WHEN** a referenced inline command is renamed without changing its UUID, a subsystem is edited, and its own interface is present only in the partial basis
- **THEN** the packet preserves the command UUID and the byte-identical native interface version
- **AND** reverse export and promotion preserve the new qualified selector without materializing the interface in the working directory
