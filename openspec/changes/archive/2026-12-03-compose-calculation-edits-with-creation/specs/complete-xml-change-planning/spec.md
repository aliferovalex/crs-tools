## ADDED Requirements

### Requirement: Compose scoped edits with creation from complete XML

Complete preparation SHALL be able to combine verified changes of existing calculation resources or measured root text with new metadata objects compiled from the same complete export. The final candidate SHALL verify the complete target XML, the created objects and their registrations, and preserve unaffected native records.

#### Scenario: An existing form cannot be rebuilt while creating an object

- **WHEN** a caller adds a constant and changes a calculation type description and the configuration comment in the same complete tree
- **AND** an unchanged form uses a standard column the installed compiler cannot write
- **THEN** the packet includes the new constant, its registration and both edits
- **AND** the existing form and both calculation links remain unchanged

#### Scenario: The compiler omits or changes a proposed creation

- **WHEN** a new object or its registration cannot be verified against the complete target and the final native graph
- **THEN** no candidate packet is published
