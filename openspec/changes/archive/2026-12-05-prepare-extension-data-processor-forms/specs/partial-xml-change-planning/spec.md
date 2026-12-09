## ADDED Requirements

### Requirement: Extension CFE preparation reconciles own data processors and their managed forms

Extension CFE preparation SHALL prepare creation and deletion of an own root data processor with its managed forms and standalone modules. It SHALL also prepare verified changes to the form collection and form assignments of an existing own data processor.

#### Scenario: An extension creates, edits and removes a data processor branch

- **GIVEN** complete target XML adds an own data processor with modules and a default form, changes its form collection, or deletes the branch
- **WHEN** ibcmd-rs compiles and verifies the CFE
- **THEN** the packet graph includes the affected registrations, verified assignments and complete native records
- **AND** unrelated streams retain their versions and retained incoming references prevent deletion
