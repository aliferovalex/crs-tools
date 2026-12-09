## ADDED Requirements

### Requirement: Read verified extended type links on Catalog and Document attributes

CRS SHALL preserve `LinkItem=4` of verified Catalog and Document direct or tabular attributes in full XML.

#### Scenario: An attribute has a type link with item four

- **WHEN** ibcmd-rs omits the declaration and accepts a temporary projection of its type link item
- **THEN** CRS verifies the owner and attribute identities and the projected link, preserves its data path and restores the original value and native version binding.
