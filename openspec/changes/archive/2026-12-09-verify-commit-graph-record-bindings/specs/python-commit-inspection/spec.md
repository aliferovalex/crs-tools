## ADDED Requirements

### Requirement: Check graph bindings and operation markers before capture

Strict inspection SHALL verify the graph's features, relations, stored children and external versions for each written object against its verified binary header. It SHALL also verify the written and requested-only operation markers and the removal flag.

#### Scenario: An object header agrees with the plan and a graph binding differs

- **WHEN** a graph row is missing, extra or differs from the verified header field
- **THEN** inspection SHALL report the object and field before capture

#### Scenario: A language is retained in the request only

- **WHEN** the approved packet declares verified requested-only language retention
- **THEN** the graph SHALL include that language among the operation markers
- **AND** inspection SHALL accept the absence of a written header and written-header graph rows for that language

#### Scenario: The graph indicates deletion

- **WHEN** the removal flag differs from the approved list of removals
- **THEN** inspection SHALL reject the packet before capture
