## ADDED Requirements

### Requirement: Read repeated languages in verified inline metadata

CRS SHALL preserve repeated languages in the owner synonym and the supported localized fields of Catalog and Document inline attributes and tabular sections.

#### Scenario: An inline attribute or section has repeated localized entries

- **WHEN** ibcmd-rs omits a declaration and a temporary projection of its verified localized lists can be exported
- **THEN** CRS verifies the owner and child identities and restores the original ordered entries to their corresponding XML fields while retaining the original native version binding.
