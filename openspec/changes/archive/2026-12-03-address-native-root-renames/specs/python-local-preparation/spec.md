## ADDED Requirements

### Requirement: Prepare top-level renames using the native root plan

Addressed preparation SHALL accept a top-level rename while using a verified
`Configuration.Children.json` plan and whole target files. It SHALL preserve
the object's UUID and the source root outside any independently requested
changes to root registration lists.

#### Scenario: Compile a rename without Configuration.xml

- **WHEN** a caller supplies the renamed declaration and needed descendant
  whole files at their canonical paths and their original UUIDs are retained
- **THEN** CRS verifies the original UUID, name, class and registration by
  addressed snapshots and the coherent graph, and compiles the new names
- **AND** preparation with unchanged registration lists sends no root update
- **AND** the review identifies the old and new names

#### Scenario: Combine a rename with edits of the collections

- **WHEN** the same source UUID survives an explicit change to a root list
- **THEN** CRS can prepare the name, collection and position changes in one packet

#### Scenario: Refuse unsafe renames

- **WHEN** the new name collides, the source registration proof is stale, a
  required declaration is absent, or the compiled output violates the target
- **THEN** no packet is published
