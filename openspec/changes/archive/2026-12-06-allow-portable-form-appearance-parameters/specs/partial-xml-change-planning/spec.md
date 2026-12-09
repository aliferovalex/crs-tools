## ADDED Requirements

### Requirement: Prepare verified portable form appearance parameters

CRS SHALL prepare supported appearance parameter lists when adding or
editing a conditional rule in a CF or CFE form. It SHALL validate the
parameter names, types and values, require unique parameter names, preserve
the field bindings and verify the whole resulting form. A named metadata
style requires a verified UUID mapping.

#### Scenario: Apply a portable appearance parameter list to a form

- **GIVEN** a managed form with verified conditional field bindings
- **WHEN** a whole Form.xml adds or edits visibility, availability, display,
  cell marks, direct colors or the verified built-in font values
- **THEN** the packet preserves the bindings and exports the target
  appearance parameter values

#### Scenario: A new parameter value uses an unsupported representation

- **GIVEN** a submitted appearance parameter outside the verified contract
- **WHEN** CRS compares it with the original settings
- **THEN** it SHALL refuse the change unless the original provides the same
  unchanged parameter
