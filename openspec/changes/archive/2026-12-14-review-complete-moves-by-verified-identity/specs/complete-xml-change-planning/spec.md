## ADDED Requirements

### Requirement: Complete plans expose verified relocations

CRS SHALL provide the previous and projected paths of each file of a relocated UUID for review, including a previous member missing from the target.

#### Scenario: An owner exchanges names with another owner
- **WHEN** a complete plan identifies two UUID-preserving relocations
- **THEN** it provides both one-hop source-to-target mappings without following the cycle

#### Scenario: An inline command keeps its UUID under the same owner
- **WHEN** a command is renamed with or without a simultaneous module edit
- **THEN** the review pairs the previous and current module paths by owner and command UUID and distinguishes a move from a content edit
