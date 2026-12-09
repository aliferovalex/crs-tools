## ADDED Requirements

### Requirement: Extension CFE preparation changes the forms of an existing report

Extension CFE preparation SHALL prepare adding or deleting an owned managed form in an existing own report when the target XML and compiled CFE verify its collection and form assignments. CRS SHALL update the report descriptor and preserve unrelated report streams and the root.

#### Scenario: An existing report adds its default form and later removes it

- **GIVEN** a complete target adds a form and assigns it as default, or clears that assignment and removes the form
- **WHEN** ibcmd-rs compiles and CRS verifies the target
- **THEN** the packet contains the updated report and the form creation or removal
- **AND** the report's unrelated module streams and the root retain their versions
