## ADDED Requirements

### Requirement: Reuse descriptors within a pinned repository read

For an addressed source read on a platform without a selected statistics
reply, CRS SHALL reuse the initial statistics for the requested objects and
retrieve a version descriptor reply at most once per version in that read.
CRS SHALL verify the final status of all requested objects and the pinned
repository revision before returning the source snapshots.

#### Scenario: An ancestor belongs to the same repository version

- **WHEN** a managed form and its owner are selected sequentially and both descriptors belong to the same version
- **THEN** CRS selects their descriptions from one version reply and verifies both snapshots

#### Scenario: A requested object changes during the read

- **WHEN** a requested object appears, disappears, or changes version during collection, or the repository head changes
- **THEN** CRS rejects the source read before preparing a packet

#### Scenario: A new addressed request uses another repository state

- **WHEN** a caller starts a different source read
- **THEN** CRS obtains fresh statistics and descriptors for that read
