## ADDED Requirements

### Requirement: Rebind typed predefined addressing values in retained flowcharts

For an unchanged supported business process flowchart, addressed and partial
preparation SHALL match named addressing values in the verified XML with
their original native type and value UUID. The plan SHALL record the affected
stream and use the whole frozen resource and its bound files when they are
absent from the editable workspace.

#### Scenario: An unchanged flowchart uses a replaced item

- **WHEN** a provider retains an item name with a new UUID and its dependent flowchart is absent from the editable workspace
- **THEN** the packet includes the affected flowchart stream with only verified typed substitutions
- **AND** preparation preserves the declaration, graph, and unchanged companion files

#### Scenario: An unchanged flowchart still uses a deleted item

- **WHEN** the provider removes a name still referenced in the retained flowchart
- **THEN** preparation refuses to produce a packet with the retired reference

#### Scenario: An unchanged flowchart has another verified reference replacement

- **WHEN** another independently verified reference such as a custom style also changes in the same stream
- **THEN** preparation verifies the full native set of typed addressing values and the other replacement independently
- **AND** reverse export verifies the complete target resource
