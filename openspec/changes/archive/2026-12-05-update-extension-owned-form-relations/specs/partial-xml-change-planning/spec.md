## ADDED Requirements

### Requirement: Extension CFE preparation updates verified references in existing owned managed forms

Extension CFE preparation SHALL verify each changed generated type reference in an existing owned managed form against the native source and target form, its verified owner and the complete exported XML. It SHALL reconcile proven relations and keep unrelated relations and streams. A form whose class, parent or path cannot be verified SHALL be rejected.

#### Scenario: An existing owned managed form gains or loses a generated type reference

- **GIVEN** verified CFE source and target XML for an existing owned managed form and its owner
- **WHEN** ibcmd-rs compiles a whole form whose attribute gains or loses a generated type from another extension object
- **THEN** the packet contains the changed form stream and verified relation delta
- **AND** the owner and unrelated repository records retain their versions
