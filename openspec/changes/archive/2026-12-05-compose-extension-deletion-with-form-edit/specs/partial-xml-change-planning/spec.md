## ADDED Requirements

### Requirement: Extension deletion uses verified final relations

Extension CFE preparation SHALL allow removal of a stored object when all incoming relations from retained objects are absent in the final verified descriptors. It SHALL preserve original descriptors for preflight and reject any retained incoming relation before publishing a packet.

#### Scenario: An existing form stops using a report that is deleted

- **GIVEN** the complete target removes the report and the form attribute referencing its generated type
- **WHEN** CRS verifies both changes from the same CFE result
- **THEN** it includes the root registration change, the new form stream and relation map, and the report removal in one packet
- **AND** an incoming relation from another retained object still prevents preparation
