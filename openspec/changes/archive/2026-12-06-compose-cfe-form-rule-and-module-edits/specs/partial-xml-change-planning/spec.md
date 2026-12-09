## ADDED Requirements

### Requirement: Compose verified CFE conditional rules and an embedded module edit

CRS SHALL compose verified conditional appearance and embedded BSL edits for the same existing form in a single native CFE stream. It SHALL preserve native bindings and other fields and verify both complete output files before packaging.

#### Scenario: An existing rule changes together with its own form module

- **WHEN** a whole form XML changes a verified `AccountType` operand and the same form adds or edits its BSL module
- **THEN** the local packet contains one changed form stream with both edits and the original binding
