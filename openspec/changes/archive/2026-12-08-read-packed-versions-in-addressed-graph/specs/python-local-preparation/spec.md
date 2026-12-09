## ADDED Requirements

### Requirement: Preserve packed repository versions in addressed module groups

CRS SHALL read all twenty bytes of revision 6 version values from the pinned native graph and selected snapshots when preparing an addressed module group. Temporary CF version UUIDs SHALL be derived separately from the whole native token and SHALL NOT replace the repository version in the prepared artifact.

#### Scenario: An addressed group holds revision 6 owners

- **WHEN** a caller supplies whole module files for existing owners with a coherent revision 6 graph
- **THEN** preparation SHALL keep both source descriptor versions and retained external versions in full
- **AND** planning SHALL detect an intervening change in any part of either descriptor version

#### Scenario: An addressed group explicitly removes a revision 6 module stream

- **WHEN** the resource removal manifest supplies the current packed version of an existing standalone module
- **THEN** preparation SHALL remove only that stream and retain the other requested edits and versions
- **AND** a mismatch in any of the twenty bytes SHALL prevent preparation
