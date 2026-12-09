## ADDED Requirements

### Requirement: Rebind typed predefined values in a managed form absent from a partial workspace

For an unchanged managed form in a verified partial configuration baseline,
CRS SHALL infer affected predefined value references by matching the frozen
XML name with the source native type and value UUID. The plan SHALL record
the inferred route and compile the whole form from its frozen files.

#### Scenario: An unchanged form uses a replaced item

- **GIVEN** a managed form with a verified frozen declaration and stream files
- **WHEN** a provider retains an item name with a new UUID and the form is absent from the editable workspace
- **THEN** the packet includes the affected form stream with only verified typed substitutions
- **AND** preparation preserves other native fields and leaves the editable workspace intact

#### Scenario: An unchanged form still uses a deleted item

- **WHEN** a verified retained form references a predefined name deleted from the target
- **THEN** preparation refuses to produce a packet with the retired reference
