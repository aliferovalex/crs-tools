## ADDED Requirements

### Requirement: Preserve verified calculation links in submitted CF resources

Partial and addressed CF preparation SHALL project the new name of a retained calculation
item in a submitted reference only when a pinned native stream confirms
the row, section and referenced plan and item identities.

#### Scenario: An independently edited resource still uses the former name

- **WHEN** a partial submission edits a calculation resource and renames a linked item with stable UUID
- **THEN** preparation uses the current name and verifies the independent resource edit and the retained native links
