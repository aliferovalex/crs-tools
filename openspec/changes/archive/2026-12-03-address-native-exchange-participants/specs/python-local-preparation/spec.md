## ADDED Requirements

### Requirement: Address exchange-plan participants through pinned native snapshots

The addressed lifecycle SHALL compile a whole ExchangePlan Content.xml when a supported unselected participant has no exportable XML declaration and its namespace, UUID and native registration are verifiable from the pinned snapshots.

#### Scenario: Explicitly change membership

- **WHEN** an addressed whole Content.xml changes an existing participant or its AutoRecord mode
- **THEN** the packet contains the verified membership change for the selected plan
- **AND** the temporary declaration does not rewrite the participant or load a complete CF

#### Scenario: Create an exchange plan

- **WHEN** an addressed configuration update registers a new ExchangePlan with whole Content.xml
- **THEN** the packet contains the new plan and its content with the verified participant UUID and recording mode

#### Scenario: Participant cannot be verified

- **WHEN** the participant is missing or its native identity disagrees with the pinned graph
- **THEN** the operation fails before publishing a packet
