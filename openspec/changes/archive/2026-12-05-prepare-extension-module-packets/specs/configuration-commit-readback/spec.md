## ADDED Requirements

### Requirement: Verify complete revision 6 versions in module commit plans and readback

A prepared revision 6 module packet SHALL identify its source metadata revision for exact version verification. Python SHALL verify the whole 20-byte version for revision 6 and preserve the existing verification behavior for revision 5.

#### Scenario: The object advances with the expected version

- **WHEN** a repository reports the prepared object after applying a revision 6 packet
- **THEN** the descriptor check compares all 20 bytes and separately checks the retained and changed streams

#### Scenario: The extension root provides the configuration version

- **WHEN** a plan needs the version of a retained extension configuration root
- **THEN** Python reads the version from the verified native root property layout
