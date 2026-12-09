## ADDED Requirements

### Requirement: Rebind typed predefined defaults during addressed preparation

For a supported main configuration profile, addressed preparation SHALL
find typed predefined references in retained body declarations using a
coherent source revision.

#### Scenario: An unchanged default references a replaced value

- **WHEN** a whole predefined resource replaces the UUID of an existing name
- **THEN** preparation recompiles a retained body whose verified XML and native type and value identify that name
- **AND** preparation includes the changed body and provider stream while preserving unrelated bodies and resources

#### Scenario: An unchanged default still references a deleted value

- **WHEN** the provider removes the referenced name
- **THEN** preparation rejects the unresolved declaration before assembling a packet
