## ADDED Requirements

### Requirement: Compose verified stored removals with scoped complete edits

Complete preparation SHALL be able to apply verified stored removals in the same packet as an existing calculation predefined resource edit and a measured root text edit. It SHALL retain the existing checks for ownership, required references, and whole-tree equality.

#### Scenario: An unchanged form cannot be rebuilt after a stored removal

- **WHEN** a caller removes a verified stored branch and changes an existing calculation description and the root comment in a complete configuration tree
- **THEN** the packet contains the removals and both edits
- **AND** an unaffected form and its native streams remain unchanged
- **AND** the preserved calculation links are verified against the final configuration

#### Scenario: A surviving object refers to a removed object

- **WHEN** a remaining reference cannot be reconciled with the final graph
- **THEN** no candidate packet is published
