## RENAMED Requirements

- FROM: `### Requirement: Omit unchanged document form records on supported platforms`
- TO: `### Requirement: Omit unchanged document and catalog form records`

## MODIFIED Requirements

### Requirement: Omit unchanged document and catalog form records

Across supported preparation profiles, CRS SHALL omit an unchanged managed form record when only its verified path derived from its renamed document or catalog changes. The form SHALL remain in the owner's graph and its new paths SHALL remain in the local baseline.

#### Scenario: An existing document is renamed without a form edit

- **WHEN** the compiled form has its original identity, declaration, bindings, position and streams and its native path changes only by the verified new name of its directly owning document with the same UUID
- **THEN** the packet omits the form from its requests and changes
- **AND** the graph preserves the form's identity and its registration under the changed document

#### Scenario: An existing catalog with two unchanged forms is renamed

- **WHEN** a catalog retains its UUID and the native body, streams, and graph identity of both forms remain unchanged apart from their derived paths
- **THEN** the packet contains the renamed catalog and omits both unchanged form records
- **AND** the graph preserves both form UUIDs and their order under the catalog

#### Scenario: The form is edited in the same placement

- **WHEN** the renamed owner has a form with a real change to its declaration or streams
- **THEN** the packet includes the edited form and all required changed streams

#### Scenario: The observed descriptor differs from the recognized native path

- **WHEN** a supported platform returns a form descriptor that cannot be verified as the unchanged child's derived path
- **THEN** the preparation retains the existing selection behavior
