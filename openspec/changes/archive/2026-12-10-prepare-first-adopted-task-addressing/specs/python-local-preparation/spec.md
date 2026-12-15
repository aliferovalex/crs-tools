## ADDED Requirements

### Requirement: Prepare the inherited addressing of a first adopted task

CRS SHALL prepare an initially adopted Task that inherits main-configuration addressing, using the verified main CF. CRS SHALL validate the addressing register, current performer, main addressing attribute and any addressing dimensions against their native declarations and ownership. An inherited addressing attribute SHALL retain its target UUID and its verified adoption binding.

#### Scenario: An adopted task inherits configured addressing

- **WHEN** a new adopted task inherits a register, main addressing attribute and current performer and declares an adopted addressing attribute without local addressing overrides
- **THEN** its packet preserves the declared feature UUID and adoption state
- **AND** the inherited addressing stays in the main CF while the CFE uses the native unset assignments and inherited dimension state

#### Scenario: The main addressing dimension is outside its register

- **WHEN** the main CF gives an addressing attribute a dimension outside the assigned information register
- **THEN** preparation fails before producing a packet.
