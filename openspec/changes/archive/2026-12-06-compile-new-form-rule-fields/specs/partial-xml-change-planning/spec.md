## ADDED Requirements

### Requirement: Prepare conditional rules with new local fields

For an existing managed form in CF or CFE, CRS SHALL prepare a supported
conditional appearance edit together with new local fields of the verified
types. CRS SHALL compile the projected whole layout, derive the new field
bindings from verified compiled declarations and require unchanged
identities and native records for retained bindings. CRS SHALL verify the
whole form XML and the module before packaging.

#### Scenario: An added field is used by a rule in the same form edit

- **GIVEN** a whole Form.xml that adds a verified local field and uses it in
  a supported conditional rule
- **WHEN** CRS prepares the edit from the original form
- **THEN** the packet contains the new declaration and the rule bound to
  the compiled field ID

#### Scenario: An existing rule also binds a column of the same table

- **GIVEN** a managed form whose rule binds a ValueTable column
- **WHEN** an edit adds another direct column and another comparison
- **THEN** the new binding uses the existing table ID and the compiled
  column ID, and the retained binding preserves its native records

#### Scenario: The compiler changes the submitted field identity

- **GIVEN** a rule for a new local field whose compiled ID or type disagrees
  with the whole submitted form
- **WHEN** CRS finishes the staged form
- **THEN** preparation refuses to publish the packet
