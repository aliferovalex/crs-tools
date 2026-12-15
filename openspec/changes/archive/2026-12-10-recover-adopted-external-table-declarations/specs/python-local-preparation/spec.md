## ADDED Requirements

### Requirement: Recover the declaration of an adopted external table

CRS SHALL recover complete XML for an adopted external table and its inline adopted fields when their native registration and property states match the measured profiles. Recovery SHALL use the native registrations, verify the table output with the compiler and retain the original native records.

#### Scenario: An adopted external table has known property groups

- **WHEN** ibcmd-rs cannot export the property group of the adopted external table and the table and fields match the supported profiles
- **THEN** CRS exports a local projection and restores the complete table declaration, property values and original adoption bindings
- **AND** preparation can use the declaration for ordinary verification of a native CFE target.

#### Scenario: The Designer reorders the property-state pairs

- **WHEN** Designer saves a table comment change and the table or fields list the same verified property states in a different order with the same adoption bindings
- **THEN** CRS accepts the reordered pairs during body verification and retains the native target body in the package.

#### Scenario: An unverified property state is encountered

- **WHEN** the table or an adopted field has a property group outside the documented profile or the projected export does not match the confirmed declaration
- **THEN** CRS reports the export failure before producing a package.
