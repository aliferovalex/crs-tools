## ADDED Requirements

### Requirement: Read witnessed native form decorations

CRS SHALL preserve verified label and picture decorations in a whole managed form.

#### Scenario: An older form contains a supported decoration

- **WHEN** a managed form contains a witnessed revision 12 label or picture decoration
- **THEN** the complete and addressed exports include the decoration, context menu and tooltip with their verified identity and link the output to the original form stream

#### Scenario: The form includes an unverified decoration

- **WHEN** a native decoration or its exported controls fail the witnessed shape or identity checks
- **THEN** CRS does not publish the projected form as complete XML

#### Scenario: An older table excludes standard commands

- **WHEN** a managed form has a witnessed revision 70 table whose native exclusion IDs are known
- **THEN** the complete XML retains the corresponding excluded commands for that table

#### Scenario: CF compilation normalizes unrelated fields during a title-only edit

- **WHEN** a whole-form edit changes only verified plain label titles and a supplied CF fails the native verification due to unrelated normalization
- **THEN** CRS can retain the original form fields and transfer only the compiled native title records, subject to the normal native and whole XML verification
