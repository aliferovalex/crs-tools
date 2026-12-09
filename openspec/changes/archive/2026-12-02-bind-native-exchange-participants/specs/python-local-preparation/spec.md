## ADDED Requirements

### Requirement: Resolve native participants when compiling exchange plan content

Partial preparation SHALL supply a temporary compiler declaration for a known participant of a selected ExchangePlan Content.xml when its XML declaration is unavailable and its native registration and compiler layout can be verified.

#### Scenario: Preserve or edit an existing native participant

- **WHEN** a whole Content.xml preserves a reference to a native-only participant or changes its AutoRecord value
- **THEN** the compiled Content records the verified UUID with the requested recording mode
- **AND** compilation does not replace the participant body with a temporary declaration or require its export into the working directory

#### Scenario: Create a plan with a native participant

- **WHEN** a new plan is submitted with its whole Content.xml and an existing participant without XML
- **THEN** the packet contains the new plan and its content with the verified participant UUID and recording mode
- **AND** the existing participant retains its native body and files

#### Scenario: Unverified participant or recording mode

- **WHEN** a reference cannot be bound to a verified existing or submitted declaration, or the compiled binding differs from the requested value
- **THEN** partial preparation does not publish a packet with that binding
