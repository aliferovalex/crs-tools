## ADDED Requirements

### Requirement: Compare the content of a page of changed objects

The CLI and MCP SHALL accept an optional `content` mode for comparing two versions. XML mode SHALL provide addressed XML and BSL changes where supported. Native mode SHALL provide native stream changes. Content and required context SHALL be fetched for the selected page only. The default comparison SHALL continue to return descriptions without fetching content.

#### Scenario: Compare a page of changes in reverse order

- **WHEN** a caller supplies two committed versions, `content`, and pagination
- **THEN** the result identifies the version UUIDs and returns addressed comparisons for the selected page in the requested direction
- **AND** an unavailable XML representation is marked on its object without removing other changed objects from the page

#### Scenario: A version is replaced during comparison

- **WHEN** a historical version identity within the range used for the comparison changes during reading
- **THEN** the comparison reports a history conflict without returning mixed snapshots
