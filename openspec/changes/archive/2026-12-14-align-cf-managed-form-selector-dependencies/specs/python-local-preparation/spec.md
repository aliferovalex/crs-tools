## ADDED Requirements

### Requirement: Consistent CF managed form selector dependencies

CRS SHALL preserve the same verified command owner dependencies for equivalent managed form changes prepared from complete, partial or addressed CF inputs.

#### Scenario: Commands added or redirected

- **WHEN** an existing or new form has verified external command selectors in its compiled layout
- **THEN** the packet graph includes the corresponding stored owners without writing unchanged command targets
- **AND** independent strong relations retain their strength

#### Scenario: Last use removed

- **WHEN** a verified source command is absent from the target form and the owner is no longer used
- **THEN** its weak dependency is removed while preserving unrelated dependencies

#### Scenario: Invalid native evidence

- **WHEN** a typed selector does not match the compiled action or its owner
- **THEN** that selector cannot justify a change to the graph
