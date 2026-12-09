## ADDED Requirements

### Requirement: List repository object locks

The CLI and MCP SHALL expose a read-only, paged list of locks from the repository object statistics response.

#### Scenario: Filter object locks

- **WHEN** a caller supplies a repository profile and optional object and lock owner UUIDs
- **THEN** the result includes only matching current locks, with the object UUID, owner UUID, object version and captured time
- **AND** the request neither acquires nor releases any lock
