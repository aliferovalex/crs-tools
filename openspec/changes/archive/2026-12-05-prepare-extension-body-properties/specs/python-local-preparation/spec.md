## ADDED Requirements

### Requirement: Prepare verified extension body property changes

For an existing object in the base_cfe route, Python SHALL allow a changed body only when the verified compiler export identifies its matching whole declaration and the native scalar transitions match the permitted XML property transitions without changing graph tokens or layout. The packet SHALL use the exact compiled packed body and preserve unaffected stream versions. When a body and stream belong to the same object, they SHALL be written as one packet record.

#### Scenario: An extension version and a module change together

- **WHEN** the verified target changes the extension Version property and a module
- **THEN** the packet includes the root body and module change together
- **AND** the ordinary commit plan reports the target configuration version

#### Scenario: The compiler changes an unexplained token

- **WHEN** the XML or native body contains changes outside the permitted property transitions
- **THEN** preparation refuses to publish a ready artifact
