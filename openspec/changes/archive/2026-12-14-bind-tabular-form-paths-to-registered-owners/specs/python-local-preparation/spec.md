## ADDED Requirements

### Requirement: Registered native tabular form paths
Local CF preparation SHALL support managed form table paths rooted in a registered stationary main object with unavailable XML when the native tabular section, field chains and generated types can be proved. The temporary owner SHALL be limited to compiler input.

#### Scenario: Change a column without writing the owner
- **WHEN** a managed form table binds to an existing section and switches between a custom column and its standard line number
- **THEN** addressed and partial preparation SHALL reproduce the full-input body, streams and dependencies using the registered section and column identifiers or standard code
- **AND** only the form SHALL require a write or capture when no other changes were submitted

#### Scenario: Insufficient evidence for a column
- **WHEN** a required section or attribute is absent from the current owner features, the native chain differs or identities conflict across forms
- **THEN** preparation SHALL reject the incomplete proof before publishing a package

#### Scenario: Standalone field backed by a tabular section
- **WHEN** a managed form field references a row, indexed column, row count or column total without a separate table control
- **THEN** CRS SHALL prove the native path including index or aggregate components and stage only the required section and real columns
- **AND** an index on a collection aggregate SHALL NOT be accepted
