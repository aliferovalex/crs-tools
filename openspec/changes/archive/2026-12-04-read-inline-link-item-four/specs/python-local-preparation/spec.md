## ADDED Requirements

### Requirement: Preserve extended type links during supported inline metadata compilation

CRS SHALL preserve or apply verified Catalog and Document type links with `LinkItem=4` when the whole owner can be compiled with the required context.

#### Scenario: A whole declaration contains a type link with item four

- **WHEN** the owner is compiled for preparation
- **THEN** reverse export checks the complete target including the original or edited data path and item.
