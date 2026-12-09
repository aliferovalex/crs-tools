## ADDED Requirements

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
