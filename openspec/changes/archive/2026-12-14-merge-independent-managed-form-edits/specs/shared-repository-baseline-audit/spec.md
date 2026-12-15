## ADDED Requirements

### Requirement: Merge independent managed form edits during task updates

For existing managed form layouts of CF and CFE workspace.update SHALL combine independent edits to properties of stable, uniquely identified owners. Preview and apply SHALL use the same rules and report eligible files in auto_merged and incompatible files in conflicts. No operation SHALL write to 1C.

#### Scenario: Different controls or different properties

- **WHEN** the two sides change different properties on one control or properties on distinct controls of a managed form
- **THEN** the resulting XML SHALL preserve both changes, the control hierarchy, inherited base and unaffected bytes
- **AND** committed, staged and working edits SHALL remain separate

#### Scenario: Conflicting edits or structural ambiguity

- **WHEN** the same property is edited differently or the identity, containment, order or inherited base cannot be verified
- **THEN** the file SHALL block the entire task update without changing task files, index or branch
- **AND** the operation SHALL NOT fall back to a line-based merge
