## ADDED Requirements

### Requirement: Rebind predefined subkonto during addressed preparation

For a supported primary configuration profile, addressed preparation SHALL
discover affected account predefined resources from the coherent metadata
context and version-pinned native reads.

#### Scenario: Only the provider resource is submitted

- **WHEN** a whole predefined provider resource gives a used name a new UUID
- **THEN** preparation includes the provider and affected account resource streams
- **AND** preparation derives unchanged account XML from the verified source and preserves unrelated native records

#### Scenario: Deleting a value used by an unchanged account

- **WHEN** an addressed change deletes a provider name still requested by an unchanged account
- **THEN** preparation rejects that change before producing a package
