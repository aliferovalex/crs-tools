## ADDED Requirements

### Requirement: Git snapshot contains the configuration and extensions of an environment

CRS SHALL publish one review snapshot for a configured environment with main configuration XML under `src/cf` and extension XML under `src/cfe/<name>`. CRS SHALL record the independently verified repository identity, endpoint, target revision and coverage of each component in the snapshot manifest. It SHALL preserve a previous branch tip if component validation or the expected-tip update fails.

#### Scenario: An extension advances and the main configuration stays at the same revision

- **WHEN** a configured extension supplies a verified later revision while the main configuration and the other extensions are unchanged
- **THEN** the new commit updates the extension subtree and the manifest and preserves the other subtree identities.

#### Scenario: A component has incomplete export coverage

- **WHEN** an accepted component export has partial coverage
- **THEN** the manifest identifies the partial coverage, and the publication requires confirmed deletion evidence before treating an unexported path as removed.

#### Scenario: A worktree has local edits

- **WHEN** a new verified snapshot advances the source reference while a review worktree has local edits
- **THEN** CRS preserves the local checkout and exposes the new snapshot through its source reference.

### Requirement: Preview synchronization from an explicit environment registry

CRS SHALL expose a read-only workspace.sync preview through CLI and MCP for a configured CF and named extensions. It SHALL identify the source branch, previous and current revisions, and per-component actions without fetching configuration data, compiling, writing Git or changing a checkout or repository.

#### Scenario: An existing snapshot gains another extension

- **WHEN** an environment includes a new extension, a changed source and a verified unchanged source
- **THEN** CRS plans initial export, refresh and reuse respectively, preserving the independent version of each source.

#### Scenario: A selected-object pilot is present

- **WHEN** a legacy selection matches the current main version
- **THEN** CRS still plans initial publication of the main configuration.

#### Scenario: Inconsistent or unavailable component

- **WHEN** a source cannot be confirmed, a stored path disappears, or a revision or binding conflicts
- **THEN** the preview is blocked, identifies the affected path and reports other component results without substituting a source or planning deletion.

#### Scenario: An agent inspects the workspace tool catalog

- **WHEN** the MCP client lists workspace operations
- **THEN** it distinguishes the read-only environment preview from the separate existing single-profile workspace.refresh operation that can write local files.

### Requirement: Apply environment sync to local Git only

CRS SHALL default workspace.sync to preview. Only explicit boolean dry_run=false SHALL allow local publication. It SHALL read 1C repositories without mutation, preserve existing unchanged component tree IDs, verify each new export and recheck all source heads before a single conditional branch update.

#### Scenario: Add several extensions to an existing snapshot

- **WHEN** a configured extension has no previous tree and the previous components have not changed
- **THEN** CRS exports the new extension from verified native data, reuses the unchanged subtrees without downloading their content and publishes a single successor commit.

#### Scenario: An export or final check fails

- **WHEN** a component is unavailable, deleted from the registry, fails native verification, changes revision during staging, or the branch tip is stale
- **THEN** CRS refuses publication without changing the branch or checking out files.

#### Scenario: Repeating a successful synchronization

- **WHEN** every registered component already matches the published snapshot
- **THEN** CRS returns the same commit without invoking the exporter or creating another commit.
