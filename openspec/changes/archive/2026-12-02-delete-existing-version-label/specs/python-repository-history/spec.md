## ADDED Requirements

### Requirement: Delete a label from an existing version

The existing label plan and apply commands SHALL accept an explicit delete operation with the exact current label name. The plan SHALL show the full existing label with an empty after state. Apply SHALL require the hash of the current reviewed plan and explicit execution.

#### Scenario: Approve label deletion

- **WHEN** the current version and label match the approved plan
- **THEN** CRS sends one native removal request for the approved version number
- **AND** CRS verifies that the same version exists without the label

#### Scenario: Missing, changed or unexpected label

- **WHEN** the version does not have one matching label or the approved state has changed
- **THEN** CRS rejects the request before issuing a write

#### Scenario: Cannot verify outcome

- **WHEN** the request fails or read-back cannot confirm the approved outcome
- **THEN** CRS reports an unknown outcome and performs no automatic retry
