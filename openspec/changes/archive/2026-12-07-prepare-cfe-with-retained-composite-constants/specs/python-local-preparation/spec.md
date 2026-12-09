## ADDED Requirements

### Requirement: Prepare CFE changes with a retained composite constant type

When the stock compiler rejects an otherwise verified CFE because of a witnessed composite constant declaration, CRS SHALL prepare eligible changes through a temporary projection and verify the whole restored candidate before publication.

#### Scenario: An edit keeps the verified composite type

- **WHEN** a retained own constant has the same confirmed primitive and defined type alternatives in the working XML
- **THEN** CRS compiles the temporary primitive projection and restores the original native type pattern in the verified candidate
- **AND** an unchanged constant keeps its original packed record and stays out of the changed packet and capture set

#### Scenario: The target requests an unverified composite type

- **WHEN** the target type differs and the supported projection cannot prove the replacement
- **THEN** CRS rejects that projection without publishing a candidate that merely retains the old type
