## ADDED Requirements

### Requirement: Merge independent BSL edits during task updates

For existing regular UTF-8 BSL modules in configuration and extension trees, workspace.update SHALL combine independent line edits relative to the shared base. The CLI and MCP SHALL return sorted auto_merged paths for proven combinations. The operation SHALL never write to 1C.

#### Scenario: Independent lines and staged changes

- **WHEN** a module has independent incoming and task edits, including adjacent replaced lines
- **THEN** preview SHALL identify the module without editing the task
- **AND** apply SHALL preserve the separate committed, staged and unstaged edits and the original bytes of unaffected lines
- **AND** repeating the update SHALL leave the result unchanged

#### Scenario: Ambiguity or competing edits

- **WHEN** competing edits affect the same lines or insertion point, or a collision cannot be safely merged
- **THEN** the conflicting paths SHALL block the entire task update without writing conflict markers or losing local changes
- **AND** non-BSL collisions, untracked files and deleted modules SHALL retain the existing file-level checks
