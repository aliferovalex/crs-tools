## ADDED Requirements

### Requirement: Extension CFE preparation packages own enumerations

CRS SHALL prepare own root enumeration creation or removal from complete CFE exports that compile and export faithfully. For an existing enumeration it SHALL accept changes to its whole declaration's values that retain the value identities and can be verified in ibcmd-rs output. It SHALL preserve the generated type IDs and unmodified dependents. It SHALL reject removing a whole enumeration while repository links to it remain.

#### Scenario: An enumeration and a constant using it are created together

- **WHEN** a complete submitted CFE export adds an own enumeration with values and a constant typed with its generated reference type
- **THEN** the packet includes the root registrations, enumeration features and the constant's dependency on the enumeration

#### Scenario: The enumeration values are reordered

- **WHEN** submitted values retain their UUIDs while changing order and the declarations export faithfully after compilation
- **THEN** the packet contains the new native order and preserves the generated type identities and the unchanged dependent declarations
