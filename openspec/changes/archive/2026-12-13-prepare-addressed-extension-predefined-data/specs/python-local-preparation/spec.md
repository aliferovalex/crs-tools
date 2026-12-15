## ADDED Requirements

### Requirement: Addressed predefined data in an extension
Local preparation SHALL support whole predefined files for existing own extension objects when the verified compiler output changes only selected resources. It SHALL preserve native owner registrations, body bytes and unaffected stream versions, and verify incoming references before retiring a predefined identity.

#### Scenario: An own object gains or edits predefined data
- **WHEN** a whole predefined file targets a registered own object and the retained provider context is sufficient
- **THEN** preparation verifies the compiled names and identities and emits only the selected native changes with their packed versions

#### Scenario: An existing value is retired
- **WHEN** an addressed change retires an identity that could be referenced outside the temporary extension
- **THEN** preparation checks the remaining typed consumers on the pinned revision and rejects a dangling reference or unavailable required proof before packaging

#### Scenario: An input file is omitted
- **WHEN** a request contains other changes but omits an existing predefined file
- **THEN** omission alone does not remove that stream

#### Scenario: Surviving identities exchange names
- **WHEN** an existing name is reassigned to another identity and an omitted consumer still refers to the previous identity
- **THEN** the addressed packet is rejected if the full change requires an additional native record for that consumer
