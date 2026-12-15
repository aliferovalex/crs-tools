## ADDED Requirements

### Requirement: Prepare explicit Type states of newly adopted inline fields

CRS SHALL prepare checked and extended Type states of a newly adopted attribute or column using the verified main CF. CRS SHALL match any CheckValue against the inherited native type and verify the full CFE by reverse export.

#### Scenario: An adopted attribute adds a type owned by the extension

- **WHEN** a new adopted field extends its Type with a reference to a catalog in the target CFE
- **THEN** its native Type state records the declared TypeId and the packet graph includes the catalog dependency

#### Scenario: A checked Type differs from the original field

- **WHEN** CheckValue does not match the main CF type of the bound field
- **THEN** preparation refuses to publish a candidate
