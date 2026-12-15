## ADDED Requirements

### Requirement: Prepare an adopted XDTO schema from addressed extension sources

CRS SHALL prepare addition or replacement of a whole schema for an existing
adopted XDTO from pinned addressed extension sources. The resulting packet
SHALL affect only that owner, preserve its adoption and dependency graph,
and verify the complete schema and its native stream version.

#### Scenario: An existing adoption receives a schema

- **WHEN** a caller supplies the complete schema for a pinned existing
  adopted XDTO, with an unchanged declaration if it is included
- **THEN** the packet contains the verified schema and only the required native
  schema state change
- **AND** preparation uses selected snapshots without a complete CFE or graph
