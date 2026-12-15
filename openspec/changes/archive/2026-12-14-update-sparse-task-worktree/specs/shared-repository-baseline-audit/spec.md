## ADDED Requirements

### Requirement: Update a sparse task from its environment

The CLI and MCP SHALL provide workspace.update with a non-applying preview by default. It SHALL read the environment using workspace.sync unless explicitly asked to use the local mirror only. It SHALL never write to 1C.

#### Scenario: New component versions

- **WHEN** a preview finds new versions that have not yet been published locally
- **THEN** the response SHALL distinguish pending refresh from the conflict assessment of known commits
- **AND** an explicit apply SHALL synchronize the mirror first and assess the resulting commit

#### Scenario: Localized module changes on a partial mirror

- **WHEN** the delta and scoped exports prove unchanged bodies, paths and non-module files against the previous partial index
- **THEN** synchronization MAY reuse the previous tree and replace only verified changed modules
- **AND** an incomplete proof SHALL NOT be published as a module-only update

#### Scenario: Independent task edits

- **WHEN** the verified mirror has advanced without conflicting task changes
- **THEN** apply SHALL integrate the pinned commit, retain local edits and existing task commits, and preserve sparse checkout
- **AND** repeating the update on the same commit SHALL not create an extra commit

#### Scenario: Conflicts or stale bindings

- **WHEN** incoming paths conflict with staged, unstaged, untracked or committed changes
- **THEN** the response SHALL identify conflicts and preserve the task branch, index contents and working files
- **AND** an unrelated checkout or stale expected commit SHALL be rejected
