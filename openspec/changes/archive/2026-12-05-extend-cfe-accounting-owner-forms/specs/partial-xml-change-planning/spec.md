## ADDED Requirements

### Requirement: Extension preparation handles managed forms of accounting and calculation owners

CRS SHALL prepare compiler-verified creation and removal of own managed forms of charts of accounts, charts of characteristic types, accounting registers and calculation registers. It SHALL verify native default form assignments, ownership, and final dependencies.

#### Scenario: An existing owner receives a default managed form

- **WHEN** the target CFE adds a managed form to an existing own chart or register and assigns it as the default
- **THEN** the packet contains the new form with its native stream and the verified owner registration and assignment

#### Scenario: Removal of a default managed form

- **WHEN** the target CFE removes a form and clears or changes its default assignment
- **THEN** the packet carries the verified removal and assignment and preserves the other streams of the owner

#### Scenario: An existing owner selects a different registered default form

- **WHEN** the target changes the default assignment between retained forms
- **THEN** the packet includes the verified owner body, and the form declarations, streams and stored relations retain their original versions
