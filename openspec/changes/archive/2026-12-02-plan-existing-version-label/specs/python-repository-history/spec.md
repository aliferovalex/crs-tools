## ADDED Requirements

### Requirement: Set a label on an existing repository version

The CLI and MCP SHALL prepare a read-only label plan for a concrete existing version. The plan SHALL include the target profile, repository identity, account, version number and UUID, comment of that version, and before and after labels. An apply request SHALL require explicit execution and the SHA-256 of that same plan. The MCP SHALL only expose apply when repository configuration writes are enabled.

#### Scenario: Approve an available version

- **WHEN** a caller applies the exact approved plan for a version without a label
- **THEN** CRS issues a single create-label request for the approved version and checks the version identity and label by reading it back

#### Scenario: Replace an existing label

- **WHEN** a caller explicitly requests replacement and applies the plan for the one existing label
- **THEN** CRS issues a single label write for that version and verifies the replacement by reading it back

#### Scenario: A different label or version appears

- **WHEN** the version identity or reviewed metadata has changed, or creation is requested on a version with a different label
- **THEN** CRS rejects the request before issuing a write

#### Scenario: The exact label already exists

- **WHEN** the approved version already has the desired label and comment
- **THEN** CRS reports that label without sending a write

#### Scenario: Write outcome cannot be verified

- **WHEN** the response to a create-label request is lost or the read-back cannot confirm the approved label
- **THEN** CRS reports an unknown outcome and performs no automatic retry
