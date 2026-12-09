## ADDED Requirements

### Requirement: Project a renamed CFE type in a retained managed form

Complete CFE preparation SHALL apply the stable type-name projection to an
existing managed form only after verifying the source stream binding,
stable form ownership and the native TypeId in the corresponding form
field. It SHALL preserve the submitted XML and confirm the projected form
against the compiled result.

#### Scenario: An existing form uses a renamed type owner

- **WHEN** a managed form still names a renamed type owner and the source and final generated TypeIds agree
- **THEN** preparation uses the current XML type name and retains the unchanged native form and stream

#### Scenario: A form layout edit accompanies the rename

- **WHEN** a user also changes the layout of an existing form that refers to the type
- **THEN** preparation includes the edited form stream, verifies its complete content and retains its unchanged type binding
