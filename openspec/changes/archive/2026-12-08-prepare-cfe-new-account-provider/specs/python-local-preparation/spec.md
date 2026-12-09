## ADDED Requirements

### Requirement: Create and assign a subkonto provider in one CFE package

For a verified own account chart, CRS SHALL prepare reassignment to a newly
declared characteristic types chart in the same CFE package. When there are
no retained consumers of the previous provider, it MAY be removed by the
same requested change.

#### Scenario: An existing account chart is assigned to a new provider

- **WHEN** the target CFE XML registers a new characteristic types chart and references it from an existing account chart
- **THEN** one package contains the registration, new provider and verified account chart changes
- **AND** the graph binds the account chart to the new provider

#### Scenario: The previous provider is retired with the reassignment

- **WHEN** the target also removes the previous provider and no surviving object depends on it
- **THEN** the same package removes it and the resulting native configuration exports to the requested tree

#### Scenario: The new provider takes the previous provider's name

- **WHEN** the provider UUID changes and the account XML still uses the same declared names
- **THEN** CRS verifies the new UUID in the assignment and resolves the retained subkonto names against the new provider's predefined values
