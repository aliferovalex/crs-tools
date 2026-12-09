## ADDED Requirements

### Requirement: Verify committed identities for historical reads

Object history and both version and single-object comparisons SHALL confirm the version UUIDs used by the read against committed history before returning the result. CLI and MCP SHALL identify the versions in their successful results by number and UUID.

#### Scenario: An observed version is replaced or removed

- **WHEN** a version within the observed read range changes identity while the operation reads historical descriptions or content
- **THEN** the operation returns `history_changed` without publishing a partial or mixed result

#### Scenario: A later version is appended

- **WHEN** a commit adds a version above the observed upper bound
- **THEN** the operation returns the requested history or comparison for the original range
