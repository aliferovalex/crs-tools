## ADDED Requirements

### Requirement: Rebind typed predefined addressing values in unchanged CFE flowcharts

For an unchanged supported CFE flowchart whose addressing value names a
retained own provider, CRS SHALL use the same verified value replacement as
for other retained XML resources. Recovery SHALL verify the original typed
pair, exact native substitutions and the reverse export of the whole resource.

#### Scenario: An own predefined item keeps its name with a new UUID

- **GIVEN** a native CFE with a retained flowchart that addresses a predefined value of its own configuration
- **WHEN** an edit replaces the predefined UUID and leaves the flowchart XML unchanged
- **THEN** the packet includes the provider stream and the affected flowchart stream
- **AND** preparation preserves the process body and verifies the packed version of the updated stream

#### Scenario: An unchanged CFE flowchart addresses a deleted value

- **WHEN** the provider removes a name still referenced in the unchanged flowchart
- **THEN** preparation refuses to produce a packet with the retired reference
