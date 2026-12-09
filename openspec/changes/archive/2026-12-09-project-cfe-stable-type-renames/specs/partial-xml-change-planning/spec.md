## ADDED Requirements

### Requirement: Project a renamed CFE type with stable native identity

Complete CFE preparation SHALL reuse verified native type identity when
projecting the new name of a generated type in a metadata declaration. It
SHALL preserve the user XML, recheck the projection when building the plan,
and verify the compiled native records against the effective declarations.

#### Scenario: An existing command references a renamed enumeration

- **WHEN** an enumeration is renamed in a CFE with its UUID and generated TypeIds preserved
- **AND** an existing metadata declaration still uses the former name of its proven native type
- **THEN** preparation uses the new XML type name and retains unchanged consumer records and streams

#### Scenario: A consumer also has an explicit edit

- **WHEN** a declaration referencing the stable type also changes an independent property
- **THEN** preparation verifies that property and includes the changed consumer in the package
