## MODIFIED Requirements

### Requirement: Addressed predefined data in an extension
Local preparation SHALL support whole predefined files for existing own extension objects when the verified compiler output changes only selected resources and proven derived consumers. It SHALL preserve native owner registrations, body bytes and unaffected stream versions, and verify incoming references before retiring a predefined identity.

#### Scenario: An own object gains or edits predefined data
- **WHEN** a whole predefined file targets a registered own object and the retained provider context is sufficient
- **THEN** preparation verifies the compiled names and identities and emits only the selected and verified derived native changes with their packed versions

#### Scenario: An existing value is retired
- **WHEN** an addressed change retires an identity that could be referenced outside the temporary extension
- **THEN** preparation checks the remaining typed consumers on the pinned revision and rejects a dangling reference or unavailable required proof before packaging

#### Scenario: An input file is omitted
- **WHEN** a request contains other changes but omits an existing predefined file
- **THEN** omission alone does not remove that stream

#### Scenario: Surviving identities exchange names
- **WHEN** an existing name is reassigned to another identity and an omitted consumer still refers to the previous identity
- **THEN** preparation includes a proven native substitution in the reviewed packet or rejects preparation if the required consumer cannot be verified

#### Scenario: A retained form or flowchart uses a replaced value
- **WHEN** the original stream contains a typed reference to a predefined value replaced under the same name
- **THEN** preparation verifies the inferred native change against the complete original stream, reports the additional owner and stream before capture and keeps the submitted XML diff limited to explicit edits

#### Scenario: Unexplained consumer output
- **WHEN** the compiler omits an inferred substitution or changes unrelated bytes in the derived stream
- **THEN** preparation rejects the result before publishing a packet
