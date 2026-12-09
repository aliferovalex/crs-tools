## ADDED Requirements

### Requirement: Extension preparation preserves language versions on reorder

CRS SHALL prepare a compiler-verified permutation of a CFE root's existing
languages. CRS SHALL check the source and target collection by UUID and
verify the moved source descriptor positions. A position-only language
record SHALL retain its UUID, packed body, stream versions and exact
20-byte original and local versions.

#### Scenario: Existing languages exchange positions

- **WHEN** the root Language collection has the same members in a different order
- **THEN** the packet updates the root registration and only the affected descriptor positions
- **AND** the language declarations and default language stay unchanged

#### Scenario: A moved language is also edited

- **WHEN** a moved language has a verified declaration edit
- **THEN** the packet contains its changed body and a new local version
- **AND** other position-only languages retain their existing versions
