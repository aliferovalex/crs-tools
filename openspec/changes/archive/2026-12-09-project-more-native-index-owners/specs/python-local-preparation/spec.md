## ADDED Requirements

### Requirement: Prepare native additional indexes for verified CF owners

CRS SHALL prepare whole index XML files for verified accounting registers
and charts of accounts using the same projected compiler route as
information registers where ibcmd-rs can express the verified selectors.
CRS SHALL also accept a verified native donor for the owner's table.
It SHALL verify native owner and field identity,
and the entire projected result, before installing a stream under the
owner's verified native key.

#### Scenario: An index of an existing owner changes

- **WHEN** a whole index XML selects proven fields of that owner
- **THEN** CRS installs the compiled stream after verifying the full index XML
- **AND** the declaration body and other streams are preserved when unchanged

#### Scenario: The target selects an unverified table or field

- **WHEN** an index references a table or field outside the verified projection
- **THEN** CRS rejects the preparation

#### Scenario: The installed compiler has no alias for a verified field

- **WHEN** an index uses a known native field code without a compiler alias
- **THEN** CRS SHALL require a native donor and verify its registration and the whole index XML
