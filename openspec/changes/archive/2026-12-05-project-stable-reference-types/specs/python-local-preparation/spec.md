## ADDED Requirements

### Requirement: Addressed preparation resolves retained generated type names

Addressed preparation SHALL resolve unchanged typed selectors in existing declarations after a stable-UUID rename when their original native TypeId and the final registration are verified. CRS SHALL preserve explicit type edits and verify the assembled configuration by reverse export.

#### Scenario: An existing declaration uses a renamed reference type

- **WHEN** a declaration keeps its reference to a stable generated TypeId and the referenced object has a new readable name
- **THEN** preparation uses the name from the target declaration and preserves the native TypeId

#### Scenario: A separate declaration property is edited

- **WHEN** the user changes a separate property alongside the type owner rename
- **THEN** the packet preserves the property edit and the unchanged native type binding
