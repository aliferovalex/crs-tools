## ADDED Requirements

### Requirement: Preserve predefined identities in historical managed forms

Historical restoration SHALL verify the native owner and item identities
of predefined values in whole managed Form.xml files with each endpoint's
verified repository context.

#### Scenario: An existing selector now refers to a different UUID

- **WHEN** a managed form contains a predefined choice value whose qualified
  name has been reused for a different item UUID
- **THEN** restoring the form alone reports a conflict without a packet
- **AND** a joint restoration with the historical value provider can produce
  a single verified packet

#### Scenario: Preserve literal UUID text

- **WHEN** a choice parameter contains both a typed predefined value and a
  string containing a UUID
- **THEN** identity checks apply to the typed value
- **AND** the submitted literal remains unchanged in the compiled form
