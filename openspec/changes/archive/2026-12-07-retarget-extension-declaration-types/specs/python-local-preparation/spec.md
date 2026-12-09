## ADDED Requirements

### Requirement: Prepare verified declaration type substitutions after CFE replacement

CRS SHALL prepare the retained declaration when a verified same-name type replacement changes its native Type field and its complete XML remains equivalent. CRS SHALL prove the native type slots and reconcile the declaration's repository relations.

#### Scenario: An unchanged declaration retains the qualified name of a replaced type

- **WHEN** a CFE replaces a type owner under its prior name with a new UUID and TypeId
- **THEN** the packet preserves the declaration identity and updates its verified native Type slots and repository relation
- **AND** unrelated body values and streams retain their contents

#### Scenario: An overlay leaves obsolete references in retained CFE declarations

- **WHEN** a verified replacement causes strict reverse export to identify only retained declaration bodies with supported reference layouts and equivalent XML
- **THEN** CRS can rebuild those bodies from the complete target XML using the compiler
- **AND** CRS uses only the identified bodies from the rebuild, verifies the complete reverse export and checks the native substitutions before publishing the packet

#### Scenario: An unchanged selector names an inline field of the replaced owner

- **WHEN** a retained declaration references a field by its qualified path and the replacement gives that field a new UUID
- **THEN** CRS verifies the same typed field path and the two native owner identities before permitting the field UUID substitution
