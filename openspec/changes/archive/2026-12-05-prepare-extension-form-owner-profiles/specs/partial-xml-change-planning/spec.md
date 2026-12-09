## ADDED Requirements

### Requirement: Extension CFE preparation uses verified managed form profiles for additional owners

Extension CFE preparation SHALL use the native managed form collection and assignment profiles for own business processes, tasks, exchange plans, charts of calculation types and information and accumulation registers after compiler verification. New owners' native references to other declared extension objects SHALL be checked against the compiled graph and included in the repository descriptors.

#### Scenario: An extension creates a business process and its task with managed forms

- **GIVEN** verified target XML registers a business process and its task together with their default managed forms
- **WHEN** preparation reconciles the compiled CFE with the repository snapshots
- **THEN** the packet contains both owners and forms and the business process relation identifies the task by UUID

#### Scenario: An extension removes form owner branches

- **GIVEN** an extension contains these owners and their managed form collections
- **WHEN** the target removes their complete branches without retaining incoming references
- **THEN** the packet removes the owners, forms and their streams according to the verified source collections
