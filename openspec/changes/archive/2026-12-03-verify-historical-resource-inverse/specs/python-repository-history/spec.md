## ADDED Requirements

### Requirement: Verify ambiguous historical resource exports by inverse compilation

Historical restoration SHALL accept a supported resource discovery diagnostic
only after a scoped export candidate is independently compiled in the
respective pinned endpoint context and proves the full original native values.

#### Scenario: Restore a changed resource with a verified inverse

- **WHEN** ibcmd-rs reports an exact stream discovery warning and the scoped
  candidate can be verified against the historical and current state
- **THEN** CRS prepares the whole historical resource as an addressed change
- **AND** the compiler context is derived from each respective pinned endpoint
- **AND** other verified files can be included in the same packet

#### Scenario: Reject a lossy or unproven candidate

- **WHEN** a required declaration or resource is unavailable, the inverse
  fails, or the compiled values differ from the original native values
- **THEN** CRS publishes no packet containing the unproven resource
- **AND** existing exact-unchanged retention remains available only when its
  independent native checks pass

#### Scenario: Prepare locally

- **WHEN** CRS verifies or rejects the candidate
- **THEN** it sends no capture, commit or history mutation requests
