## ADDED Requirements

### Requirement: Extension preparation verifies changes to document journal and filter criterion reference declarations

CRS SHALL prepare compiler-verified changes to eligible reference declarations of own document journals and filter criteria, including retargeted document and field identities. It SHALL preserve unrelated native records and verify the resulting repository graph against the complete target CFE export.

#### Scenario: An existing journal and criterion change their references

- **WHEN** the submitted XML changes a registered document, criterion field, or criterion reference type
- **THEN** the packet contains the corresponding verified native identities and removes superseded links that no longer have another use

#### Scenario: A reference cannot be verified

- **WHEN** a listed document, field, or type cannot be resolved in the compatible compiler context and repository inventory
- **THEN** preparation refuses to produce a usable packet
