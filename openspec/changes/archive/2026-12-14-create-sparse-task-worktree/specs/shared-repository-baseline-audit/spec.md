## ADDED Requirements

### Requirement: Sparse task worktree from a local environment

The CLI and MCP SHALL create a new local task branch and sparse linked worktree from the checked storage branch of a named environment, without contacting any 1C server or updating the storage branch.

#### Scenario: Selected objects in multiple components

- **WHEN** a caller supplies a new task name and literal paths in the main configuration and an extension
- **THEN** the worktree SHALL start at the pinned storage commit and contain the manifest, selected component roots, requested files, matching object subtrees for declarations and available ancestor declarations
- **AND** the response SHALL identify the commit, branch, checkout, component versions and selected files

#### Scenario: Invalid or conflicting selection

- **WHEN** the expected commit differs, a selected component is not bound to the mirror, a path is unsafe or missing, or the branch or destination already exists
- **THEN** the command SHALL fail without overwriting existing branches or working files
