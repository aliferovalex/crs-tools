## ADDED Requirements

### Requirement: Prepare the first verified form visibility rule

CRS SHALL prepare the first conditional visibility rule on an existing managed
form in CF or CFE when the source native settings contain no rules and both
the source and submitted form declarations prove the selected fields. CRS SHALL generate
the native field and owner chains, preserve other form settings, and verify
the whole resulting form XML before packaging.

#### Scenario: Apply a rule to existing local fields

- **GIVEN** a managed form with a Boolean attribute and an AccountType column
  in an existing ValueTable
- **WHEN** a whole Form.xml adds a supported visibility rule comparing these fields
- **THEN** the package contains both native bindings with the declared IDs
  and exports the target rule

#### Scenario: A field declaration differs

- **GIVEN** a first rule whose supplied field ID or type disagrees with
  the original native declaration
- **WHEN** CRS attempts to establish the rule binding
- **THEN** it SHALL NOT construct a binding for the conflicting declaration
