## ADDED Requirements

### Requirement: Prepare CFE language membership changes after a requested-only reorder

When CFE language collection membership changes, CRS SHALL derive retained language positions from the verified target root registration, even when repository descriptors retain positions from an earlier order.

#### Scenario: An insertion or removal follows a requested-only reorder

- **WHEN** the verified root and a retained language descriptor report different source positions
- **AND** the submitted change adds or removes a language
- **THEN** CRS SHALL preserve the retained language's UUID and unedited content version while requesting its target root position
- **AND** the packet SHALL write only the root and actual creations, content changes and removals
- **AND** readback SHALL verify the final ordered root collection and the retained content
