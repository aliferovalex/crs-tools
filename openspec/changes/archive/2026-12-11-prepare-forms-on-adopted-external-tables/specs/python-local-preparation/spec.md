## ADDED Requirements

### Requirement: Prepare local managed forms of a retained adopted external table

CRS SHALL prepare adding and removing a local managed form at an existing adopted external table from complete XML or a verified target CFE. CRS SHALL verify the retained table and external source bindings, the native form collection and any declared local default form assignment. The table and its field bindings SHALL be preserved.

#### Scenario: An adopted table receives a local list form

- **WHEN** the complete target adds a local managed form and assigns it as the default list form of the same adopted table
- **THEN** the packet adds the form and its stream and updates the existing table registration and assignment
- **AND** planning requests capture of the existing table.

#### Scenario: A local form and its assignment are removed

- **WHEN** the target removes the local form and clears its assignment without remaining references
- **THEN** the packet removes the form and its stream and updates the table without changing its adoption or field registrations.
