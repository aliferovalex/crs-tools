## ADDED Requirements

### Requirement: Extension preparation verifies languages and document numerators

CRS SHALL prepare compiler-verified creation, edits and removal of own
languages and document numerators in a complete CFE export. CRS SHALL verify
their registration, changed properties and native references in the
repository packet using the source archive and complete target CFE export.

#### Scenario: Creation with assignments

- **WHEN** a new language or document numerator is registered and selected by a configuration or document in the same export
- **THEN** the packet includes the root registration and resolves each assignment to the compiled UUID

#### Scenario: Editing an existing declaration

- **WHEN** the language code or supported numbering properties change while the registered UUID stays the same
- **THEN** preparation verifies the compiled fields and preserves unrelated bodies and repository relations

#### Scenario: Removal with surviving references

- **WHEN** a language or numerator is absent from the target root collection
- **THEN** preparation verifies removal only when no surviving object refers to its UUID
- **AND** same-packet assignment changes update the affected relations
