## MODIFIED Requirements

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
- **AND** collisions without a supported merge strategy, untracked files and deleted modules SHALL retain the existing file-level checks

## ADDED Requirements

### Requirement: Merge independent XML properties during task updates

For existing UTF-8 CF and CFE metadata declarations workspace.update SHALL combine independent edits to distinct existing properties of UUID-identified objects. Preview and apply SHALL share the same eligibility rules as well as the auto_merged and conflicts fields. No operation SHALL write to 1C.

#### Scenario: Distinct properties in a stable declaration

- **WHEN** the two sides change different qualified property names on a stable object, even on one line
- **THEN** the result SHALL contain the independently changed elements and preserve all other bytes
- **AND** identical edits SHALL be applied once and separate committed, staged and working changes SHALL remain separate

#### Scenario: Ambiguous or unsupported XML

- **WHEN** both sides change one property differently, identity or structure changes, or the declaration cannot be verified
- **THEN** the path SHALL block the entire task update and the task files, index and branch SHALL be preserved
- **AND** XML SHALL never be resolved using the line merge strategy
