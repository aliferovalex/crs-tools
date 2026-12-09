## ADDED Requirements

### Requirement: Project verified composite type ordering after CFE replacement

CRS SHALL project the compiler order of verified generated reference alternatives in an unchanged CFE declaration when same-name replacement changes their TypeIds.

#### Scenario: A replacement TypeId changes relative order within a composite field

- **WHEN** a retained field declares the same verified generated references and a replacement moves one variant in canonical TypeId order
- **THEN** CRS compiles a temporary XML projection with those alternatives in the verified target order
- **AND** the original XML and field identity stay intact and only the allowed native alternatives and other approved slots can differ
