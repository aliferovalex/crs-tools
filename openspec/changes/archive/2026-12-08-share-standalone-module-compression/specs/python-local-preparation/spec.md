## ADDED Requirements

### Requirement: Use one verified compression profile for standalone module streams

For existing objects with revision 6 on 8.3.27, address-based preparation and extension preparation SHALL use the verified native compression profile for changed standalone module streams recorded in a known owner slot. The repository version of a written stream SHALL be derived from its actual packed bytes.

#### Scenario: An addressed group edits standalone modules

- **WHEN** preparation verifies changed standalone module files for existing owners with revision 6 on 8.3.27
- **THEN** the packet SHALL use the same raw DEFLATE parameters as single module preparation and report each written stream's actual SHA-1
- **AND** the versions of retained streams SHALL be preserved

#### Scenario: An extension compiler supplies a differently packed module

- **WHEN** a verified changed standalone module of an existing CFE object is supplied in a packed representation on 8.3.27
- **THEN** preparation SHALL verify its decoded bytes and use the native module compression profile
- **AND** verified packed bytes of other resources SHALL be retained
