## ADDED Requirements

### Requirement: Complete file changes follow owner membership

CRS SHALL classify the addition or removal of a file in a complete object export by the prior and target sets belonging to the same UUID.

#### Scenario: An adopted file matches a former occupant
- **WHEN** a relocated object adds a member at a path previously occupied by identical bytes belonging to another object
- **THEN** the complete plan includes the member as changed for the new owner

#### Scenario: Both physical paths retain their contents
- **WHEN** a complete preparation changes two native stream payloads but their exported files remain byte-identical at each physical path
- **THEN** each native change note identifies the stream owning the path in the verified target export
