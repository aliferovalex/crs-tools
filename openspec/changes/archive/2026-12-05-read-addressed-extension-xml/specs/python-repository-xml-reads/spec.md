## ADDED Requirements

### Requirement: Read addressed extension XML from revision 6 snapshots

Python SHALL accept the complete revision 6 version tokens when preparing a temporary compiler image for addressed XML and BSL reads. Any derived UUIDs SHALL remain confined to temporary compiler service records. Repository versions and native output SHALL retain all twenty bytes.

#### Scenario: An extension object can be represented by the compiler

- **WHEN** a selected object and its required context carry revision 6 metadata
- **THEN** the temporary compiler representation accepts the exact native stream inventory
- **AND** the response returns XML and BSL after the existing compiler coverage checks succeed

#### Scenario: A compiler cannot represent a requested asset

- **WHEN** the inventory or compiler output fails verification
- **THEN** the read reports the XML representation as unavailable and retains the native result when requested
