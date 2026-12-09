## ADDED Requirements

### Requirement: Prepare DefaultLanguage without Configuration.xml

The native root plan SHALL support an optional `default_language` edit with before and after values. A value SHALL be a UUID for a registered Language in the applicable graph or null. The root collections query SHALL include the current value in supported native layouts. Preparation SHALL use the native token produced by ibcmd-rs.

#### Scenario: Choose or clear the language

- **WHEN** a caller changes DefaultLanguage in a native root plan
- **THEN** addressed and partial preparation produce the selected language UUID or a cleared property
- **AND** they preserve unrelated root bytes and unchanged language declarations

#### Scenario: Prepare several related changes

- **WHEN** the same plan creates or removes a language, or edits DefaultRoles
- **THEN** the packet can contain those edits together
- **AND** DefaultLanguage cannot reference a removed object or a non-language UUID

#### Scenario: Compare the edit with the current source

- **WHEN** the current value matches neither the before nor the after value
- **THEN** preparation refuses the stale edit
- **AND** a repeated already-applied edit remains a no-op

### Requirement: Verify incoming native DefaultLanguage changes

Partial baseline advancement SHALL accept independently received changes to DefaultLanguage only when the source and received values match the applicable Language registrations and all changed root bytes are explained by supported edits.

#### Scenario: An independent default language change is received

- **WHEN** an independently received configuration root changes its verified default language token
- **THEN** baseline advancement records the before and after values and accepts the coherent configuration

#### Scenario: An independently received value is invalid

- **WHEN** a selected language was removed or unrelated native bytes changed
- **THEN** baseline advancement retains the previous baseline
