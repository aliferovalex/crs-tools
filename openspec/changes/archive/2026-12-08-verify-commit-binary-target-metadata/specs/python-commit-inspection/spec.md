## ADDED Requirements

### Requirement: Bind reviewed target metadata to the binary commit header

Strict inspection SHALL verify that the binary object header agrees with the reviewed target description and stable metadata proof before contacting the repository.

#### Scenario: An approved description and proof agree while the binary header differs

- **WHEN** a written object's identity, position, version token, service descriptor, feature UUIDs or relations differ from their reviewed values
- **THEN** strict inspection SHALL identify the object and field and stop before acquiring captures
- **AND** the repository-assigned own version SHALL remain a readback expectation
