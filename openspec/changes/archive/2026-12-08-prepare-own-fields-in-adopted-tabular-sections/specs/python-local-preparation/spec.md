## ADDED Requirements

### Requirement: Prepare own attributes in an adopted CFE tabular section

CRS SHALL prepare own attribute changes inside a retained adopted tabular section
of a supported adopted owner.

#### Scenario: An adopted tabular section gains or loses an own attribute

- **WHEN** the target changes the owned attributes of a retained adopted tabular section
- **AND** the declaration of the section and any adopted attributes remain unchanged
- **THEN** the packet preserves the section's native header, base binding and adopted attribute rows
- **AND** preparation verifies the updated inline UUIDs and the full reverse export
