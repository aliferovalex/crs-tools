## ADDED Requirements

### Requirement: Compose native substitutions in retained CFE declarations

CRS SHALL prepare verified TypeId and Enum value substitutions in one retained declaration body when its complete target XML is unchanged.

#### Scenario: An inline attribute retains a composite type and Enum default

- **WHEN** a CFE replaces a referenced type owner and a named Enum value under their previous names
- **THEN** the packet preserves the declaration and inline attribute identities and uses the new type and value UUIDs in the verified slots
- **AND** unrelated body values and repository relations retain their contents

#### Scenario: An overlay leaves an obsolete Enum default in a replacement declaration

- **WHEN** a same-name replacement creates a new declaration with a named Enum default whose value UUID also changed
- **THEN** CRS can obtain that declaration body from verified compilation of the complete target XML
- **AND** the body contains the target value and passes the normal checks for new declaration identities and relations
