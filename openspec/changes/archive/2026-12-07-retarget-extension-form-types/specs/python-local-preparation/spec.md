## MODIFIED Requirements

### Requirement: Prepare verified native resource substitutions after CFE replacement

CRS SHALL include a retained structured resource whose native references change according to verified same-name replacement pairs while its complete resource files remain equivalent. CRS SHALL verify the owning declaration, original and final typed references, unchanged unrelated values and the final repository relations.

#### Scenario: Role rights retain a replaced form's name

- **WHEN** a whole tree replaces a form UUID and the existing Rights.xml still names that form
- **THEN** the packet includes the role stream with the new form UUID and updates the role relation
- **AND** the role body, rights and restriction conditions retain their contents

#### Scenario: An interface retains a replaced command's selector

- **WHEN** a whole tree replaces a command UUID under the same name and the existing interface still names it
- **THEN** the packet includes the interface stream with the reviewed UUID in the command selector
- **AND** its order, command codes and visibility remain unchanged

#### Scenario: A managed form retains the qualified name of a replaced type

- **WHEN** a CFE object is replaced under its previous name with a new UUID and TypeId and the complete form files remain equivalent
- **THEN** the packet preserves the form identity and updates its native type slots and repository relation
- **AND** the form module and all other stream values retain their contents

#### Scenario: A changed stream contains an unrelated value change

- **WHEN** the compiled stream changes values outside the verified substitutions without a corresponding resource edit
- **THEN** preparation refuses to publish a packet
