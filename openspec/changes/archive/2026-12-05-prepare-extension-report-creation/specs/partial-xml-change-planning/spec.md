## ADDED Requirements

### Requirement: Extension CFE preparation creates a verified own report

Extension CFE preparation SHALL prepare a new own report registered at the root when the complete target XML and compiled CFE confirm the declaration and any standalone modules. It SHALL preserve the verified generated type identities and reject collisions. A new common form may reference the new report in the same packet.

#### Scenario: An extension gains a report and a form using it

- **GIVEN** complete target XML adds an own report with its object and manager modules and a common form whose attribute uses its type
- **WHEN** ibcmd-rs compiles and verifies the CFE
- **THEN** the packet contains both root registrations, the verified report body and module streams, and the complete form stream
- **AND** the form descriptor and final graph include the relation to the new report
