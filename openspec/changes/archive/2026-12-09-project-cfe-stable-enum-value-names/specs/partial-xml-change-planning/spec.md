## ADDED Requirements

### Requirement: Preserve design-time enum value identity during CFE name changes

Complete CFE preparation SHALL use the native enumeration TypeId and value
UUID to verify the new display name of a retained design-time reference.
It SHALL apply only a proven typed XML substitution and validate the whole
reverse export before preparing the packet. CRS SHALL reproduce the
projection when reviewing the prepared plan.

#### Scenario: An existing form or declaration uses the former name

- **WHEN** the enumeration and its value keep their native identities
- **AND** an existing source record proves the reference pair
- **THEN** preparation can use the current display name while preserving the original consumer content when it has no other edits

#### Scenario: A user also edits a consumer

- **WHEN** a consumer also changes a separate property
- **THEN** preparation includes the edited consumer and verifies its retained reference
