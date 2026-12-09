## ADDED Requirements

### Requirement: Stored partial XML preparation preserves verified stored command interface selectors

Stored partial XML preparation SHALL project a renamed role, command group, subsystem, common command or standard command owner in a command interface when the source native slot and the stable UUID prove the original binding. For a standard command it SHALL also verify the matching native action code.

#### Scenario: An existing selector follows a rename

- **WHEN** a caller renames objects used by an existing command interface
- **THEN** the effective XML uses their current paths and the unchanged native stream and version can be retained

#### Scenario: An independent interface edit accompanies the rename

- **WHEN** the caller also changes a visibility value, order, placement or selector
- **THEN** the complete compiled interface preserves that explicit edit and the verified retained bindings
