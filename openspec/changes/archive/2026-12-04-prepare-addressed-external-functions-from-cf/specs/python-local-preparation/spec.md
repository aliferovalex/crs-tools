## ADDED Requirements

### Requirement: Prepare addressed external data source functions from a compiled CF

Addressed preparation SHALL accept resource_cf with a whole external data source declaration containing a changed nonempty Function collection. CRS SHALL verify the same root and the selected registration and ordered function identities in the donor. CRS SHALL compile the surrounding declaration independently and admit only the selected native block after the whole target export and graph checks pass.

#### Scenario: An existing function changes its source expression

- **WHEN** a caller supplies the current external data source version, the whole changed declaration, and a matching resource_cf
- **THEN** the packet includes the exact native function block and validates the whole XML after assembly

#### Scenario: A new external data source contains functions

- **WHEN** a caller supplies the new declaration, its root registration and a matching resource_cf from the same configuration
- **THEN** the packet creates the source and same function identities without importing unrelated donor data

#### Scenario: The donor function contains the old expression

- **WHEN** the donor function identity matches but its expression differs from the submitted XML
- **THEN** whole-file verification rejects the package
