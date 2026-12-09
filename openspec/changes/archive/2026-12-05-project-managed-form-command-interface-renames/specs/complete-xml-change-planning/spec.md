## ADDED Requirements

### Requirement: Complete preparation refreshes verified managed form interface selectors

Complete preparation SHALL refresh stored command, command group and role selectors in NavigationPanel and CommandBar when the previous typed native slot proves a retained metadata identity.

#### Scenario: An existing form uses an object whose name changes

- **WHEN** a linked object is renamed with its UUID retained
- **THEN** its verified selector uses the current name in the effective XML
- **AND** preparation retains the original form stream and stream version if it still exports to the effective target

#### Scenario: The form is separately edited

- **WHEN** the caller also changes visibility or explicitly chooses another command
- **THEN** preparation retains the edit and verifies the whole compiled form
