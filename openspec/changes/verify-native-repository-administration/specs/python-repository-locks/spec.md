## ADDED Requirements

### Requirement: Plan and verify administrative release of a repository lock

The CLI and MCP SHALL prepare a read-only plan identifying the current lock by repository, object UUID, owner UUID and observed capture state. Application SHALL require explicit approval of the exact plan and the required repository permissions.

#### Scenario: Approve release of the identified lock

- **WHEN** an administrator applies the approved plan for the current lock
- **THEN** the CLI and MCP issue the verified native administrative operation once
- **AND** they verify the resulting lock state by reading it back

#### Scenario: Capture changed or the outcome cannot be confirmed

- **WHEN** the current state differs from the plan or the write cannot be confirmed
- **THEN** the caller receives a conflict or an uncertain outcome as applicable
- **AND** the request is not retried automatically

### Requirement: Bind a capture preview to the authenticated target

The read-only administrative release preview SHALL include the profile, address, repository alias and UUID, platform, and authenticated login. The snapshot digest SHALL cover this target as well as the observed capture and session count. The result SHALL omit credentials and session bindings.

#### Scenario: Same capture is inspected with another account

- **WHEN** the same capture is inspected under a different profile or authenticated account
- **THEN** the preview has a different digest
- **AND** repeated observations from the same target retain their digest across independent sessions
