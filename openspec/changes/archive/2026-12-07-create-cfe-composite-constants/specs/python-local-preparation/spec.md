## MODIFIED Requirements

### Requirement: Prepare CFE changes with a retained composite constant type

When the stock compiler rejects an otherwise verified CFE because of a witnessed composite constant declaration, CRS SHALL prepare eligible changes through a temporary projection and verify the whole restored candidate before publication.

#### Scenario: An edit keeps the verified composite type

- **WHEN** a retained own constant has the same confirmed primitive and defined type alternatives in the working XML
- **THEN** CRS compiles the temporary primitive projection and restores the original native type pattern in the verified candidate
- **AND** an unchanged constant keeps its original packed record and stays out of the changed packet and capture set

#### Scenario: An edit changes a verified composite type

- **WHEN** a retained own constant declares one supported primitive and one or more verified defined type alternatives
- **THEN** CRS SHALL compile the changed type pattern through the stock compiler in a temporary context and transfer the verified result to the constant
- **AND** the final whole XML and native relations SHALL reflect the target primitive parameters and defined type UUIDs

#### Scenario: An own constant acquires a composite type for the first time

- **WHEN** a new or retained own constant declares one supported primitive and one or more verified defined type alternatives and the source has no composite pattern for that UUID
- **THEN** CRS SHALL compile and verify the type using the target declarations
- **AND** the final packet SHALL include the correct constant identity and relations, with a root registration change only when required by the object lifecycle

#### Scenario: The target requests an unverified composite type

- **WHEN** the target type differs and the supported projection cannot prove the replacement
- **THEN** CRS rejects that projection without publishing a candidate that merely retains the old type
