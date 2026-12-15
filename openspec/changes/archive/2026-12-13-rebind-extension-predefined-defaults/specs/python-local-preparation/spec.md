## ADDED Requirements

### Requirement: Rebind typed extension defaults after a predefined UUID change
Full and addressed preparation SHALL support unchanged own extension data declarations whose typed defaults reference a retained predefined name assigned a different UUID. Preparation SHALL verify the complete original and target declarations and restrict native differences to independently verified slots. Each affected owner SHALL be reviewed once and retain unrelated registrations, relationships and stream versions.

#### Scenario: Another declaration and the provider itself use the old item
- **WHEN** a whole predefined file replaces a named value used by both declarations
- **THEN** preparation includes both verified body edits and the selected stream, reports the dependent identities and preserves the explicit file diff

#### Scenario: Identity substitution is ambiguous or incomplete
- **WHEN** a required declaration cannot be matched or a recovered body contains an unrelated change
- **THEN** preparation rejects the result before publishing a packet

#### Scenario: A retained reference has no replacement
- **WHEN** a referenced item is removed without a corresponding target value
- **THEN** preparation cannot publish a dangling default
