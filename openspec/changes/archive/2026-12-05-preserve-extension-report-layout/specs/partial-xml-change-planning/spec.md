## ADDED Requirements

### Requirement: Extension CFE preparation preserves the source report layout with an empty auxiliary variant form

When a verified report body uses layout 20 with a nil `AuxiliaryVariantForm` and ibcmd-rs emits layout 19 for the same report, preparation SHALL preserve the source layout and nil slot if the target XML confirms the empty property. Preparation SHALL verify the complete reverse export of the resulting CFE and SHALL reject unrelated declaration changes according to the existing packet rules.

#### Scenario: An existing layout 20 report gains an owned template

- **GIVEN** a CFE report body has a verified empty auxiliary variant form
- **WHEN** the target XML adds an owned template and the compiler emits the shorter report body
- **THEN** the resulting CFE and packet retain layout 20 and include the verified new template registration

#### Scenario: An existing layout 20 report gains a default form

- **GIVEN** the auxiliary variant form slot is empty
- **WHEN** the target registers and assigns a new default form and the compiler emits layout 19
- **THEN** preparation retains the intended default form assignment and preserves the empty auxiliary variant form slot
