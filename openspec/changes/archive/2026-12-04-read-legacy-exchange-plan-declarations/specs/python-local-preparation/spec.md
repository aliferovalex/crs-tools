## ADDED Requirements

### Requirement: Prepare changes to verified legacy exchange plan declarations

CRS SHALL prepare supported edits to a legacy exchange plan when the compiler has the required context.

#### Scenario: A legacy plan property is edited

- **WHEN** the edited declaration is compiled
- **THEN** CRS checks the complete resulting XML including the original or edited default properties and preserves unchanged dependency and resource bindings before packet preparation.

#### Scenario: An independent localized owner property is edited beside an opaque dependency

- **WHEN** a whole submitted declaration changes only verified owner comments, synonyms or presentation values
- **THEN** CRS compiles those values through ibcmd-rs and transfers only their verified slots into the original revision-33 body.
- **AND** CRS verifies complete readback and retains unchanged dependency and resource bindings.
