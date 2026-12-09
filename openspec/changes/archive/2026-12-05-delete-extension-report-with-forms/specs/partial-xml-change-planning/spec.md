## ADDED Requirements

### Requirement: Extension CFE preparation deletes a report and its owned managed forms together

Extension CFE preparation SHALL remove a report with its owned managed forms when the entire branch is removed from the verified XML and compiled CFE. It SHALL reconcile the root, prove the report's source child registrations and reject any retained incoming relation to an object in the branch.

#### Scenario: An extension report, its default form and both modules are removed

- **GIVEN** the complete target removes the report's root registration, its module files and its owned form
- **WHEN** ibcmd-rs compiles and CRS verifies the CFE
- **THEN** the packet removes the report and form records and updates the root
- **AND** a retained relation to the report or its form prevents preparing that deletion
