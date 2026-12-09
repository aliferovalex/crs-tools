## ADDED Requirements

### Requirement: Extension preparation handles managed forms of standard root owners

CRS SHALL prepare compiler-verified managed forms of own document journals, enumerations, filter criteria and settings storages using their native owner profiles. CRS SHALL verify the complete target CFE export and the corresponding repository graph.

#### Scenario: An existing standard owner receives a managed form

- **WHEN** a whole declaration adds a managed form and assigns it to a supported role
- **THEN** the packet contains the new form with its native stream and the verified registration and role of the owner

#### Scenario: A form changes assignment while the owner has other inline data or links

- **WHEN** the default assignment changes or a form is removed
- **THEN** the packet verifies the owner relationship and retained streams without losing unrelated fields, values or links
