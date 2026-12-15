## ADDED Requirements

### Requirement: Verified stored selectors in managed forms without owner XML
Addressed and partial CF preparation SHALL allow stationary existing stored commands, standard action owners, command groups and visibility roles to supply managed form selector context from their verified native records when their declarations cannot be exported.

#### Scenario: Commands on buttons and panels share native targets
- **WHEN** a whole managed layout refers to existing registered owners through buttons, panels, visibility and group fields
- **THEN** the compiler input MAY use verified native selectors in those fields
- **AND** preparation SHALL check the actual scope, action, UUID and readable inverse and add no writes for the unchanged targets

#### Scenario: Removing a dependency or rejecting an invalid one
- **WHEN** the last proven weak use disappears
- **THEN** the owner link SHALL be removed without dropping independent strong references
- **AND** stale owner state, absent registration and mismatched native slots SHALL prevent acceptance of that binding
