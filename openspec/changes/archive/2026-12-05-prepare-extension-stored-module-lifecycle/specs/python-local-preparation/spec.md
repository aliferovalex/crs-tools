## ADDED Requirements

### Requirement: Prepare changes to the stored common module collection of an extension

The repository-bound base_cfe route SHALL prepare creation and deletion of CommonModule objects with a verified configuration root registration and complete compiler export. New objects SHALL use the normal CRS creation graph and exact compiler payloads. Deleted objects SHALL retain a verified source descriptor for planning.

#### Scenario: An existing CommonModule is replaced

- **WHEN** the verified target registers a new CommonModule UUID and removes the old UUID
- **THEN** a single packet carries the changed root, newly created object and removal scope
- **AND** preparation records the proof of the final child membership and order

#### Scenario: A retained object references a deleted member

- **WHEN** the source graph has a retained reference to a removed CommonModule or its features
- **THEN** preparation refuses to publish a ready artifact
