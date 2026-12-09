## ADDED Requirements

### Requirement: Filter the repository version list by object and configuration release

The version query in CLI and MCP SHALL accept an exact configuration release string, inclusive repository version bounds, and an optional object UUID. These filters SHALL compose with the existing version filters and apply before pagination. The query SHALL remain read-only and shall not fetch object bodies or streams.

#### Scenario: Filter by release and object

- **WHEN** a caller supplies a release, version bounds and an object UUID
- **THEN** the query lists the versions with that release within the bounds where that UUID has a change record, including deletions
- **AND** pagination and the total reflect the complete filtered result

#### Scenario: Find versions with the empty configuration release

- **WHEN** a caller supplies an empty release string
- **THEN** only records with an empty release match

#### Scenario: Candidate history changes during an object scan

- **WHEN** the candidate version headers change between the start and end of an object scan
- **THEN** the query returns a history conflict without publishing a partial page
