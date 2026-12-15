## ADDED Requirements

### Requirement: Transition the local schema of a retained adopted XDTO package

CRS SHALL prepare the addition or removal of a local schema in a retained
adopted XDTO package from a verified target CFE. CRS SHALL verify the complete
schema resource and match its presence to the controlled native property state.

#### Scenario: An adopted XDTO package gains or removes its local schema

- **WHEN** a whole CFE target adds or removes the local schema of an existing adopted package
- **THEN** the packet contains the corresponding body state and adds or removes the schema stream
- **AND** the existing UUID, adoption binding, namespace and service dependency are preserved.

#### Scenario: The native body changes outside the proof

- **WHEN** the donor includes a native change outside the verified declaration and schema state
- **THEN** CRS rejects the preparation before publishing a package.
