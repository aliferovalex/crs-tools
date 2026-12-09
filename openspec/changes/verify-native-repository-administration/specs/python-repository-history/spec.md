## ADDED Requirements

### Requirement: Preview and verify native repository history maintenance

For each verified native history maintenance operation, CLI and MCP SHALL prepare a read-only preview identifying the repository, operation, affected versions, and expected effect on version history and labels. Each execution SHALL require explicit approval of that exact plan.

#### Scenario: Apply a verified history operation

- **WHEN** an administrator explicitly approves and applies a valid plan
- **THEN** CRS invokes the matching native operation once
- **AND** CRS reads the resulting version history to verify the approved outcome

#### Scenario: Repository history changed since preview

- **WHEN** the version identities, affected range or labels differ from the approved plan
- **THEN** no operation is sent and the plan must be prepared again

### Requirement: Bind a maintenance preview to the authenticated target

The read-only history maintenance preview SHALL include a `target` containing the profile, server address, repository alias and UUID, platform, and authenticated login. The snapshot digest SHALL cover this target as well as the complete observed history and selected operation. The result SHALL omit credentials and session bindings.

#### Scenario: Same history is read through a different target

- **WHEN** a caller changes profile, repository address or authenticated account while reading the same version rows
- **THEN** the preview identifies the actual selected target and has a different digest
- **AND** pagination alone does not change the digest
