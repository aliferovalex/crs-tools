# python-repository-locks Specification

## Purpose

Let repository users inspect which objects are currently locked and who holds each lock through the shared Python CLI and MCP.

## Requirements

### Requirement: List repository object locks

The CLI and MCP SHALL expose a read-only, paged list of locks from the repository object statistics response.

#### Scenario: Filter object locks

- **WHEN** a caller supplies a repository profile and optional object and lock owner UUIDs
- **THEN** the result includes only matching current locks, with the object UUID, owner UUID, object version and captured time
- **AND** the request neither acquires nor releases any lock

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

### Requirement: Identify repository lock and session owners by login

The lock and session list queries SHALL accept an optional exact, case-insensitive login filter named `user_name`. They SHALL support `include_user_names` to return the recorded login in each listed row without exposing other user fields. The queries SHALL stay read-only and preserve their default output.

#### Scenario: Filter by login

- **WHEN** a caller supplies a login, optionally together with a user UUID
- **THEN** only records matching all supplied filters are counted and paginated
- **AND** an unknown login yields an empty result

#### Scenario: Include owner logins

- **WHEN** a caller requests owner logins
- **THEN** each row on the returned page contains `user_name` with the recorded login or null if its UUID is absent from the user list
- **AND** the response omits password data, user rights and binding details

#### Scenario: Preserve default request

- **WHEN** a caller supplies neither a login filter nor a request for owner logins
- **THEN** the query does not request the repository user list and its existing response shape is preserved

### Requirement: Inspect a capture for administrative release

The Python CLI and MCP SHALL provide a read-only preview for a selected object UUID. It SHALL identify the repository and the observed capture by owner UUID, object version and capture time, report the owner's observed active session count, and return a digest of that complete observation.

#### Scenario: Inspect a stable capture

- **WHEN** the selected object is captured and the capture tuple is unchanged across the session read
- **THEN** the tool returns the capture and session count without exposing session bindings or releasing the lock
- **AND** repeating the same observation returns the same digest, which changes when the capture or the observed session count changes

#### Scenario: Capture missing or changed

- **WHEN** the selected object has no observed capture or the capture tuple changes during the read
- **THEN** the tool fails with the matching reason without a repository write
