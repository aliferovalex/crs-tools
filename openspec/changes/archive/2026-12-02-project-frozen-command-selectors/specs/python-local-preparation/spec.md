## ADDED Requirements

### Requirement: Preserve frozen main section command selectors after renames

CRS SHALL project renamed roles, command groups, common commands and recognized standard command owners into the verified main section interface when its XML is absent from the partial working tree. Command projections SHALL verify the native owner or command UUID and the command code.

#### Scenario: Rename four targets in one package

- **WHEN** a role, command group, common command and catalog used by a standard command are renamed
- **THEN** the packet preserves the four UUIDs and the byte-identical native interface version
- **AND** reverse export and promotion preserve all new selectors without materializing the interface in the working directory
