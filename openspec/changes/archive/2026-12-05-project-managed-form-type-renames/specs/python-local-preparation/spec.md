## ADDED Requirements

### Requirement: Addressed preparation resolves retained generated types in managed forms

Addressed preparation SHALL resolve unchanged type names in top-level attributes of an existing Form.xml after a stable-UUID rename, when the corresponding attribute in the verified native form stream has the original TypeId. CRS SHALL preserve explicit form edits and verify the whole effective XML by reverse export.

#### Scenario: An existing form property is edited alongside a rename

- **WHEN** a managed form still uses the former readable type name and the user edits another layout property
- **THEN** the packet preserves the layout edit and its type retains the original native TypeId

#### Scenario: The form only reflects the retained TypeId under its new name

- **WHEN** the form has no independent edit and the readable name changes after recompilation or export
- **THEN** the unchanged native form stream keeps its version
