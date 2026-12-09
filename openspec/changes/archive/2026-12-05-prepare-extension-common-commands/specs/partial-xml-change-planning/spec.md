## ADDED Requirements

### Requirement: Extension CFE preparation packages own common commands and command groups

For complete CFE exports that compile and export faithfully, preparation SHALL support creation and removal of own common commands and command groups. It SHALL preserve the compiler's command module and verify the Group property against the exact native group reference. Group reassignment SHALL preserve unrelated graph links and SHALL leave platform groups outside the repository graph.

#### Scenario: An extension creates a common command with its group and module

- **GIVEN** a complete target adds a common command and a command group to the extension root
- **WHEN** ibcmd-rs compiles the command with its module and selected group
- **THEN** the packet contains the exact registered declarations, module stream, and graph relation to the new group

#### Scenario: A command moves off a group that is removed

- **GIVEN** an existing own command refers to an existing group
- **WHEN** the target selects a different group, edits the command module and removes the old group
- **THEN** the packet updates the assignment and module, keeps unrelated relations and removes the old group
- **AND** preparation fails if another retained object still refers to the removed group

#### Scenario: An existing common command acquires its own command interface

- **GIVEN** a complete target adds the command's whole CommandInterface.xml and it compiles faithfully
- **WHEN** CRS prepares the verified CFE delta
- **THEN** the packet adds the interface at the CommonCommand stream slot with its verified dependencies
- **AND** the declaration body, command group relation and module stream stay intact
