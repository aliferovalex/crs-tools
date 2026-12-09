## ADDED Requirements

### Requirement: Extension CFE preparation creates a report with owned managed forms

Extension CFE preparation SHALL prepare a new own report with its managed forms when the complete target XML and compiled CFE confirm their declarations, ordered registration and streams. It SHALL encode the report and form relations and preserve any verified default form assignment.

#### Scenario: An extension gains a report and its default managed form

- **GIVEN** a new report declares and selects a new owned managed form containing a complete layout and a module
- **WHEN** ibcmd-rs compiles the target and CRS verifies the CFE
- **THEN** the packet contains the updated root collection, the report and its registered form
- **AND** the form streams and the report's default form assignment come from the verified CFE
