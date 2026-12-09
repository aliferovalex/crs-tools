## ADDED Requirements

### Requirement: Prepare repeated-language presentation edits with retained dependencies

CRS SHALL prepare supported Catalog and Document presentation-only edits with repeated languages even when an unchanged referenced declaration cannot be exported.

#### Scenario: An unchanged referenced type is opaque

- **WHEN** a whole submitted declaration changes only verified presentation fields and the source or target contains repeated language entries
- **THEN** CRS compiles those entries using ibcmd-rs, retains all unedited native fields and verifies the whole target XML before packet preparation.
