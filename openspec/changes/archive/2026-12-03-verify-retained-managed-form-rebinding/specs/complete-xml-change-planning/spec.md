## ADDED Requirements

### Requirement: Rebind generated types in a retained managed form

When a complete XML replacement changes the generated type identity referenced by a retained managed form, CRS SHALL prepare the entire form resource in the target metadata context and verify the resulting stream against the source form XML and final type inventory. CRS SHALL preserve the retained form declaration unless it requires a replacement of its own.

#### Scenario: An unchanged form attribute references a replaced task

- **WHEN** a task is replaced by another task with the same XML name and a common managed form keeps its task-reference attribute
- **THEN** the packet includes the retained form's interface stream with the new generated type and no reference to the retired type
- **AND** the declaration body and unrelated native records remain unchanged

#### Scenario: An authored managed form is compacted onto one line

- **WHEN** a new or retained managed form is submitted as compact XML during scoped bootstrap of the complete change
- **THEN** CRS can add line breaks to the compiler's copy after proving it equals the submitted form XML
- **AND** the authored file, all form properties and compiled-content checks are preserved

#### Scenario: The compiler inserts layout properties that change the native form

- **WHEN** the compiled form adds `WindowOpeningMode=DontBlock` or `Group=Vertical` where the submitted form omitted the property and the platform preserves that omission
- **THEN** CRS does not count that result as a verified form, even when its types and layout elements otherwise match
