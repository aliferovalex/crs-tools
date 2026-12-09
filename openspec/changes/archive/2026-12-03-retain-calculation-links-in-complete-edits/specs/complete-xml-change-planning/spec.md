## ADDED Requirements

### Requirement: Retain verified native calculation links in complete preparation

Complete preparation SHALL verify a whole Predefined.xml edit for an existing calculation plan when the original native Base and Leading cells can satisfy the selected links. It SHALL preserve the verified source cells, run a whole-configuration comparison, and keep unselected records unchanged for resource-only edits.

#### Scenario: Complete XML changes a calculation type description

- **WHEN** a caller changes a description in a complete configuration tree and leaves the existing references unchanged
- **THEN** the packet contains a verified calculation stream with the new text and the original Base and Leading links
- **AND** an unrelated object which cannot be recompiled by the installed version is preserved through resource-scoped compilation

#### Scenario: Another declaration changes in the same complete tree

- **WHEN** the compiler builds a combined change and emits the same ordered linked values without their plan IDs
- **THEN** CRS reuses the verified native cells before comparing the entire resulting configuration
- **AND** the packet contains both requested changes

#### Scenario: Complete XML asks for an incompatible leading link

- **WHEN** the installed compiler loses the plan UUID of a changed link and the old cell cannot satisfy the submitted reference
- **THEN** comparison rejects the proposed packet
