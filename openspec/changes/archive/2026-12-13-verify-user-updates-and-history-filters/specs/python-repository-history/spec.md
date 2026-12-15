## ADDED Requirements

### Requirement: Shared version selector and exact object history

History queries and commit checks SHALL build equivalent version selectors through a shared filter. Object filtering SHALL retain exact membership, total count and consistency checks before pagination.

#### Scenario: Query a version or the full history

- **WHEN** either caller selects all versions or one number, with or without the labels-only option
- **THEN** both emit the same XML selector with labels enabled and recursion disabled

#### Scenario: A server cannot guarantee exact object membership

- **WHEN** a server filter does not reliably distinguish changes of the selected UUID
- **THEN** the client uses the objects of each candidate version, including deleted entries, and rejects a changed version list

#### Scenario: An object selector is verified for the platform

- **WHEN** a caller requests history.versions or history.object with a UUID on 8.5.1.1529
- **THEN** the client narrows the candidate list with mask 4 and one nonrecursive object reference, checks membership and reuses the selector for the consistency read
- **AND** commit verification still checks the entire committed version without an object filter
