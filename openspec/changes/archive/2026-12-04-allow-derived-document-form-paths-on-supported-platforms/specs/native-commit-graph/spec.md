## RENAMED Requirements

- FROM: `### Requirement: Omit unchanged document form records on platform 8.5.1.1529`
- TO: `### Requirement: Omit unchanged document form records on supported platforms`

## MODIFIED Requirements

### Requirement: Omit unchanged document form records on supported platforms

Across supported preparation profiles, CRS SHALL omit an unchanged managed-form record when only its verified path derived from its renamed owner changes. The form SHALL remain in the owner's graph and its new paths SHALL remain in the local baseline.

#### Scenario: An existing document is renamed without a form edit

- **WHEN** the compiled form has its original identity, declaration, bindings, position and streams and its native path changes only by the verified new name of its directly owning document with the same UUID
- **THEN** the packet omits the form from its requests and changes
- **AND** the graph preserves the form's identity and its registration under the changed document

#### Scenario: The form is edited in the same placement

- **WHEN** the renamed document has a form with a real change to its declaration or streams
- **THEN** the packet includes the edited form and all required changed streams

#### Scenario: The observed descriptor differs from the recognized native path

- **WHEN** a supported platform returns a form descriptor that cannot be verified as the unchanged child's derived path
- **THEN** the preparation retains the existing selection behavior
