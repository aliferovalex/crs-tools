## ADDED Requirements

### Requirement: Prepare adopted extension templates from a verified CFE

CRS SHALL prepare common and nested adopted templates using the verified native type, base UUID, owning collection and whole resource. The native stream SHALL match the override state and its complete export. CRS SHALL reject an inconsistent state, changed adoption binding, or retained reference to a removed template.

#### Scenario: An adopted template gets a whole resource override

- **WHEN** the verified target adds a complete template override and retains the template type, UUID, registration and adoption binding
- **THEN** the packet contains the new stream and the changed declaration state
- **AND** other registrations and stream versions are preserved

#### Scenario: The extension returns a template to inheritance

- **WHEN** the verified target CFE removes a stored override while retaining the adopted template
- **THEN** the packet removes the stream and sets the native state to inheritance without replacing the object

#### Scenario: Register or remove an adopted template

- **WHEN** the verified target changes the membership of a root or adopted owner's template collection
- **THEN** the packet updates the proper registration and adds or removes the whole adopted template record

#### Scenario: An override is outside the platform's template support

- **WHEN** a whole override other than a spreadsheet document targets a platform earlier than 8.5.1
- **THEN** preparation refuses the override

### Requirement: Recover the adopted template declaration during reverse export

CRS SHALL use a temporary projection of a recognized native template property to complete reverse export. The recovered declaration SHALL be bound to the template identity and registration, and the compiler export SHALL preserve other files and the original template stream.

#### Scenario: An inherited template owner is unreadable in the first export

- **WHEN** the compiler cannot export an inherited template and its owner due to the unrecognized property
- **THEN** CRS verifies the native ownership, projects the property, and requires complete declarations for both records after export
