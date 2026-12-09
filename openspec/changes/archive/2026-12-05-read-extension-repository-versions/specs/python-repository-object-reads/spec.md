## ADDED Requirements

### Requirement: Read extension repository descriptors with complete versions

Python SHALL validate repository source metadata revisions 5 and 6. For revision 6 it SHALL compare the full 20-byte version with the live or historical descriptor and request streams using the full token from the source snapshot.

#### Scenario: An extension object owns external streams

- **WHEN** a caller reads a current or historical object with revision 6 metadata
- **THEN** the complete Base64 versions are decoded and verified as 20-byte values
- **AND** matching external streams are requested by their exact versions and checked against the selected snapshot

#### Scenario: The final four bytes differ

- **WHEN** the server descriptor and the revision 6 metadata have different final version bytes
- **THEN** Python rejects the inconsistent snapshot

#### Scenario: A revision 5 configuration is read

- **WHEN** the existing UUID-based protocol provides the object's descriptor
- **THEN** the current UUID representation and compatibility behavior remain available
