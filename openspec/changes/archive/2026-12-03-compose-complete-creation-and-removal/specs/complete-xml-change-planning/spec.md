## ADDED Requirements

### Requirement: Compose created and removed stored objects from one complete export

Complete preparation SHALL be able to compose verified stored removals, compiled new branches and supported existing file edits into one candidate CF and packet. It SHALL verify the complete target XML, the final native graph and the native records owned by selected objects.

#### Scenario: Creation and removal accompany an existing resource edit

- **WHEN** a caller adds a constant, removes a business process and its task, and edits the calculation resource and root text in the same complete tree
- **THEN** the packet includes all verified changes
- **AND** an unaffected form and its native stream are preserved

#### Scenario: The target reuses an XML path for a different object UUID

- **WHEN** a new declaration occupies the old path of a removed object
- **THEN** the reviewed packet removes the old UUID and creates the new UUID only when the complete target and the final native graph verify

#### Scenario: A surviving reference points to a removed identity

- **WHEN** the compiled or retained objects refer to a removed identity that has not been resolved in the complete target
- **THEN** preparation rejects the candidate without publishing a packet
