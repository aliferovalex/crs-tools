## ADDED Requirements

### Requirement: List repository sessions

The CLI and MCP SHALL list repository users with counts of active sessions through the read-only Python repository transport. They SHALL support filtering by user UUID, including offline sessions on request, and paging. The result SHALL omit internal binding identifiers and strings.

#### Scenario: List active sessions

- **WHEN** a caller requests sessions with the default filters
- **THEN** the result lists users with at least one online session and their online counts

#### Scenario: Include offline sessions

- **WHEN** a caller requests offline sessions as well
- **THEN** the result counts online and offline sessions for each matching user, including users who only have offline sessions

#### Scenario: Server returns malformed session data

- **WHEN** the binding list, an identifier, or the online status is invalid
- **THEN** the query fails without publishing unvalidated rows or binding strings
