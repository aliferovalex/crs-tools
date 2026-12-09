## ADDED Requirements

### Requirement: Prepare filter criteria with verified defined types

CRS SHALL prepare supported FilterCriterion edits with defined type sets through ibcmd-rs and verify their complete XML readback.

#### Scenario: A local criterion edit retains or adds a defined type

- **WHEN** the compiled criterion includes a registered defined type from the verified context
- **THEN** CRS checks the complete resulting XML including the qualified type set and binds the correct dependency before preparing a packet.
