## ADDED Requirements

### Requirement: Extension CFE preparation packages own subsystem declarations

For subsystem declarations which compile and export faithfully, preparation SHALL support creation and deletion of own branches, edited child order and edited ordered Content. The packet SHALL verify native identities, collection positions and Content references against the full CFE export and preserve unrelated relations.

#### Scenario: An extension creates or removes a nested branch

- **GIVEN** a complete target adds or removes an own subtree and updates its owning collection
- **WHEN** CRS prepares the compiled change
- **THEN** the packet contains the exact stored children, positions, and created or removed records
- **AND** a retained incoming reference prevents removal

#### Scenario: A subsystem changes its content and child order

- **GIVEN** an own subsystem has two registered children and links to configuration objects
- **WHEN** its complete XML changes the order of its children and the Content list
- **THEN** the packet verifies Content paths by position against native UUIDs and updates child descriptor positions
- **AND** unrelated descriptor relations and the retained children bodies are preserved
