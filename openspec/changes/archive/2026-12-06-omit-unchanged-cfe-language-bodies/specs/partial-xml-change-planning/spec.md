## MODIFIED Requirements

### Requirement: Extension preparation preserves language versions on reorder

CRS SHALL verify a CFE language permutation by UUID against the root registration.
Unchanged languages SHALL appear in `requested` and in the descriptor graph with
their target positions and exact original and local content versions. They SHALL
be omitted from `changes` and the binary object records.

#### Scenario: Existing languages exchange positions

- **WHEN** the root Language collection has the same members in a different order
- **THEN** the packet updates the root registration and carries unchanged languages in `requested` without their own writes
- **AND** the language declarations and default language stay unchanged

#### Scenario: A moved language is also edited

- **WHEN** a moved language has a verified declaration edit
- **THEN** the packet contains its changed body and a new local version
- **AND** other unchanged languages retain their existing content versions and do not receive their own history entry

#### Scenario: Reordering after retention

- **WHEN** the verified root registration reflects a previous reorder and an unchanged language still reports its old descriptor position
- **THEN** preparation uses the root registration to compute the new order and continues to preserve unchanged language content
