## ADDED Requirements

### Requirement: Prepare own inline data of an adopted CFE catalog or document

CRS SHALL prepare own attributes and tabular sections of an adopted catalog or
document using verified compiled CFE records. Preparation SHALL preserve the
verified base UUID and check the native child identities and repository graph.

#### Scenario: An adopted owner gains an own attribute and a tabular section

- **WHEN** the complete export adds an own attribute and an own tabular section with attributes to a retained adopted owner
- **THEN** the packet updates that owner body and its inline feature identities
- **AND** preparation verifies the owner's base UUID and retains the other native data

#### Scenario: Own inline data is removed

- **WHEN** own inline data is removed from a retained adopted owner
- **THEN** the packet removes the inline feature identities and checks retained references before placement
