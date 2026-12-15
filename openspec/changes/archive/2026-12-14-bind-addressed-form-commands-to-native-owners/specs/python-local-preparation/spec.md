## ADDED Requirements

### Requirement: Addressed managed buttons with native command owners
Addressed CF preparation SHALL accept a managed form button referring to an unchanged existing common command or supported standard command when the pinned native registration and body prove the stored owner without exporting its XML. It SHALL preserve the submitted readable layout and verify the resulting action and identity.

#### Scenario: An unchanged command owner cannot be exported
- **WHEN** a managed form is added or edited and the command target is a stationary registered native object
- **THEN** the compiler MAY receive its action code and UUID in the typed command slot
- **AND** the submitted XML SHALL be verified by reverse export and only the changed objects SHALL be submitted

#### Scenario: A command disappears or its binding is unsafe
- **WHEN** a previously verified button is removed
- **THEN** preparation SHALL remove only its obsolete dependency and preserve any remaining verified uses
- **AND** missing registration, ambiguous identity or a mismatched native action SHALL prevent accepting that binding
