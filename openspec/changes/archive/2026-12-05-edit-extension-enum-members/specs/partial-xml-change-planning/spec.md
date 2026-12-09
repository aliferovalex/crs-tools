## MODIFIED Requirements

### Requirement: Extension CFE preparation packages own enumerations

CRS SHALL prepare own root enumeration and value lifecycle changes from complete CFE exports verified with ibcmd-rs. It SHALL preserve generated type IDs when editing an existing enumeration. CRS SHALL verify new UUID ownership and reject a removal while the final graph or verified native content still references the removed identity.

#### Scenario: An enumeration and a constant using it are created together

- **WHEN** a complete submitted CFE export adds an own enumeration with values and a constant typed with its generated reference type
- **THEN** the packet includes the root registrations, enumeration features and the constant's dependency on the enumeration

#### Scenario: The enumeration values are reordered

- **WHEN** submitted values retain their UUIDs while changing order and the declarations export faithfully after compilation
- **THEN** the packet contains the new native order and preserves the generated type identities and the unchanged dependent declarations

#### Scenario: Values are added and removed in an existing declaration

- **WHEN** ibcmd-rs exports a whole enumeration declaration with added or removed value identities
- **THEN** the repository feature row and readback proof contain the final value identities and preserve unrelated features
- **AND** a retained typed link to a removed value stops preparation before assembling the packet

#### Scenario: An existing form selects a surviving value

- **WHEN** a whole managed form changes its selection from a retired value to another value in the same enumeration
- **THEN** the packet contains the verified final form reference and the updated enumeration feature row
- **AND** the dependency on the enumeration remains

#### Scenario: An unchanged form refers to a value replaced under the same name

- **WHEN** ibcmd-rs can rebuild the whole form with the new UUID while retaining the same XML
- **THEN** the packet includes the recompiled stream if the only native change is the verified replacement in the value slots
- **AND** the plan lists the affected form stream
