## MODIFIED Requirements

### Requirement: Prepare native additional indexes for verified CF owners

CRS SHALL prepare whole index XML files for verified owners through the
common projected compiler route. It SHALL verify native owner and field
identity and the entire projected result before installing a stream under
the owner's verified native key. A verified native donor remains available
for an index on the owner's table.

#### Scenario: An index of an existing owner changes

- **WHEN** a whole index XML selects proven fields of that owner
- **THEN** CRS installs the compiled stream after verifying the full index XML
- **AND** the declaration body and other streams are preserved when unchanged

#### Scenario: The target selects an unverified table or field

- **WHEN** an index references a table or field outside the verified projection
- **THEN** CRS rejects the preparation

#### Scenario: A native donor is supplied

- **WHEN** an index uses a verified native donor
- **THEN** CRS verifies its registration and the whole index XML

#### Scenario: The installed compiler has no alias for a verified field

- **WHEN** an index uses a known native field code without a compiler alias
- **THEN** CRS compiles it using a placeholder with a verified native selector

## ADDED Requirements

### Requirement: Project verified standard index selectors absent from the stock encoder

CRS SHALL use verified owner profiles to read and prepare whole index
resources. When a verified standard field code has no stock encoder alias,
CRS SHALL compile the complete file with an isolated placeholder field,
verify every rewritten native selector, assign a fresh native stream version,
and compare the complete result with the target XML.

#### Scenario: An index combines standard and metadata fields

- **WHEN** a whole index file uses verified selectors from the owner's table
- **THEN** preparation preserves the native owner, index identities and order of both field groups
- **AND** unchanged declaration and companion streams retain their contents

#### Scenario: An expected placeholder or verified owner does not match

- **WHEN** the compiled resource omits an expected placeholder or references a different owner or field
- **THEN** preparation rejects the resource before packaging it
