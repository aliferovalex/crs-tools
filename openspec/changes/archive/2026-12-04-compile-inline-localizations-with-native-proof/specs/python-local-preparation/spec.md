## ADDED Requirements

### Requirement: Prepare verified inline localized edits with retained dependencies

CRS SHALL prepare supported Catalog and Document localized edits with retained dependency context when the normal overlay cannot represent a repeated language or retained extended type link.

#### Scenario: An inline localized field is changed on an existing owner

- **WHEN** a whole submitted declaration changes only supported localized fields and its source or target includes repeated languages or a retained extended type link
- **THEN** CRS compiles the edited values using ibcmd-rs and preserves all other native fields and stream versions.
- **AND** CRS verifies the owner and each inline identity and compares the whole resulting XML before preparing a packet.
