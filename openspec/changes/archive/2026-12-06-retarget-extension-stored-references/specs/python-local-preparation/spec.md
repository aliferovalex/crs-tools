## ADDED Requirements

### Requirement: Prepare verified native reference substitutions after CFE replacement

CRS SHALL include a retained declaration whose verified direct native reference changes to a same-name replacement UUID, even when its complete XML has the same selector. CRS SHALL verify the original and final selector, the reviewed UUID pair, the remaining native body and the final repository relations.

#### Scenario: An existing command retains the name of its group

- **WHEN** a whole tree replaces a command group with a new UUID at the same name
- **AND** the existing command's Group still names that group
- **THEN** the packet includes the command body with the new native Group UUID and updates its relation
- **AND** the unchanged command module retains its native version

#### Scenario: An ordered list retains the name of a replaced member

- **WHEN** the compiled direct-reference list changes a UUID while the complete XML names the same objects
- **THEN** the retained declaration uses the reviewed replacement UUID in the same position
- **AND** unrelated list values, body properties and streams retain their contents

#### Scenario: The compiled declaration contains an unexplained change

- **WHEN** a changed value cannot be verified against the reviewed replacement pairs or a declared edit
- **THEN** preparation refuses to publish a packet
