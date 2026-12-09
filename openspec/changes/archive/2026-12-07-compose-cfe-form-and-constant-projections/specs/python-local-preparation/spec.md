## MODIFIED Requirements

### Requirement: Prepare CFE changes with a retained composite constant type

When the stock compiler rejects an otherwise verified CFE because of a witnessed composite constant declaration, CRS SHALL prepare eligible changes through a temporary projection and verify the whole restored candidate before publication.

#### Scenario: An edit keeps the verified composite type

- **WHEN** a retained own constant has the same confirmed type alternatives in the working XML
- **THEN** CRS compiles the temporary primitive projection and restores the original native type pattern in the verified candidate
- **AND** an unchanged constant keeps its original packed record and stays out of the changed packet and capture set

#### Scenario: An edit changes a verified composite type

- **WHEN** a retained own constant declares multiple distinct supported primitives, or supported primitives together with verified defined type alternatives
- **THEN** CRS SHALL compile the changed type pattern through the stock compiler in a temporary context and transfer the verified result to the constant
- **AND** the final whole XML and native relations SHALL reflect the target primitive parameters and any remaining defined type UUIDs

#### Scenario: An own constant acquires a composite type for the first time

- **WHEN** a new or retained own constant declares multiple distinct supported primitives, or supported primitives together with verified defined type alternatives and the source has no composite pattern for that UUID
- **THEN** CRS SHALL compile and verify the type using the target declarations
- **AND** the final packet SHALL include the correct constant identity and relations, with a root registration change only when required by the object lifecycle

#### Scenario: An own composite constant is removed

- **WHEN** the working XML removes a verified composite constant and its root registration and the stock compiler rejects the resulting root export
- **THEN** CRS SHALL use the temporary source projection to compile the deletion and verify that the final CFE no longer contains the constant
- **AND** the final packet SHALL retain the existing checks for root registrations, incoming references and capture ownership

#### Scenario: An edit removes the defined type alternatives from an existing constant

- **WHEN** a retained own constant changes from a verified composite type to one or more supported primitives
- **THEN** CRS SHALL preserve the constant identity, verify the primitive pattern and remove the former defined type dependencies from the packet

#### Scenario: The target requests an unverified composite type

- **WHEN** the target type differs and the supported projection cannot prove the replacement
- **THEN** CRS rejects that projection without publishing a candidate that merely retains the old type

#### Scenario: An edit leaves a blank line in the constant type

- **WHEN** a supported composite type edit leaves blank whitespace between child elements in the working Type field
- **THEN** CRS SHALL normalize that spacing in the compiler projection without changing the working XML
- **AND** the restored candidate SHALL still pass whole XML and native type verification

#### Scenario: An own constant acquires a verified catalog reference alternative

- **WHEN** a supported composite constant type includes a direct reference to a uniquely registered catalog
- **THEN** CRS SHALL preserve the primitive alternatives and compile the reference to the catalog's generated TypeId
- **AND** the verified object packet SHALL preserve the constant identity and carry the catalog dependency

#### Scenario: An own constant acquires verified direct reference alternatives

- **WHEN** a supported composite constant type includes direct references to uniquely registered owners with verified generated reference profiles
- **THEN** CRS SHALL preserve the primitive alternatives and compile the references to the owners' generated TypeIds
- **AND** the verified object packet SHALL preserve the constant identity and carry the verified owner dependencies

#### Scenario: An own constant has only reference alternatives

- **WHEN** a supported composite constant type contains multiple verified reference alternatives without a primitive
- **THEN** CRS SHALL compile a single verified alternative in the temporary constant declaration and compile the full type in the verified target context
- **AND** the final whole XML and object packet SHALL retain every reference alternative and its owner dependency

#### Scenario: An edit also needs a verified form projection

- **WHEN** a single CFE edit needs the supported form and constant projections
- **THEN** CRS SHALL compose the two projections for the temporary compilation
- **AND** the final whole XML and native package SHALL preserve both edits and their verified unchanged data
