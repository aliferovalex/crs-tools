## ADDED Requirements

### Requirement: Prepare the configuration prefix from whole XML

CRS SHALL verify the final native Configuration NamePrefix against the intended XML. Compiler representations used for XML preparation SHALL preserve the actual unrelated root fields in the placement packet.

#### Scenario: Change or clear the configuration prefix

- **WHEN** a caller prepares a whole XML change to the NamePrefix in a supported layout
- **THEN** the reviewed packet contains that exact value in the verified native field
- **AND** a clear writes an empty string

#### Scenario: Edit another field alongside an existing prefix

- **WHEN** a caller prepares a whole XML edit and the NamePrefix is unchanged
- **THEN** the resulting native body preserves the prefix
- **AND** unrelated fields are verified independently of any compiler projection
