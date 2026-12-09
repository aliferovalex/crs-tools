## ADDED Requirements

### Requirement: Read repository history through CLI and MCP

The CLI and MCP SHALL expose read-only paged queries for versions, labels, object history and comparison of two committed version numbers using the same profile and the Python repository transport. Version rows SHALL expose metadata and omit native file payloads.

#### Scenario: Filter by author, dates and label

- **WHEN** the caller requests versions within two calendar dates for an author and a label
- **THEN** the result includes only matching versions in descending version order, and both date boundaries are inclusive

#### Scenario: List labels

- **WHEN** the caller requests labels with a version or label name
- **THEN** the result lists matching labels with their version numbers

#### Scenario: Find changes for an object

- **WHEN** the caller supplies an object UUID and optional version bounds
- **THEN** the result lists changes for that UUID in descending repository version order, including deletion records

#### Scenario: Compare two versions

- **WHEN** the caller supplies two existing version numbers
- **THEN** the result lists added, removed and modified object descriptions at the endpoints in the requested direction
- **AND** objects absent at both endpoints are excluded
- **AND** the comparison does not request bodies, streams or full configuration snapshots
