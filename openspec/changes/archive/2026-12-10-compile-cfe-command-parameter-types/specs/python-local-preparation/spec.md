## ADDED Requirements

### Requirement: Compile own common-command parameter types from complete extension XML

CRS SHALL prepare adding, changing or clearing the parameter type of an own
common command from complete extension XML. The final body SHALL contain the
verified requested type pattern from the compiler, including resolved type
UUIDs, and reproduce the complete export.

#### Scenario: An existing command changes its parameter type

- **WHEN** ibcmd-rs rejects the type edit during CFE compilation
- **THEN** CRS uses the verified projected declaration to compile the rest
  of the edit, and checks the restored full declaration
- **AND** unchanged module content and version are preserved
