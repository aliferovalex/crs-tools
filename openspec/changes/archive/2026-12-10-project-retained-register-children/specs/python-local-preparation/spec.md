## ADDED Requirements

### Requirement: Preserve stored children during scoped adopted register field edits

CRS SHALL prepare inherited inline field changes of a retained adopted register whose named stored child registrations are unchanged. CRS SHALL omit these registrations only from the isolated compiler input and retain unchanged native child records and streams in the full CFE.

#### Scenario: An adopted register retains its local managed form

- **WHEN** a whole register declaration adds or removes inherited inline fields while its form registration is unchanged
- **THEN** the packet changes the register fields and preserves the form registration
- **AND** the form body and unchanged streams retain their versions
- **AND** the isolated compilation can complete without rebuilding an unrelated opaque provider.

#### Scenario: The form layout also changes

- **WHEN** the same target changes the layout of an existing local form and the register's inherited fields
- **THEN** the packet includes the edited form stream along with the changed register body
- **AND** the form registration and unchanged sibling streams retain their versions.
