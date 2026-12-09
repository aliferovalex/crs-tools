## ADDED Requirements

### Requirement: Rebind typed predefined defaults from a partial CF baseline

For a verified partial configuration baseline, CRS SHALL find affected
typed predefined references in retained body declarations, including
declarations absent from the editable workspace.

#### Scenario: An unchanged default uses a replaced item

- **WHEN** a provider name resolves to a new UUID in the target resource
- **THEN** the plan and packet include the affected provider stream and body declarations
- **AND** preparation derives unedited declarations from the verified frozen baseline and checks the translated native references

#### Scenario: A retained default references a deleted item

- **WHEN** the provider removes a name still referenced in the target declaration
- **THEN** preparation refuses to produce a packet with the retired reference
