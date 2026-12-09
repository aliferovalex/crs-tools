## ADDED Requirements

### Requirement: Project verified retained value names in flowchart addressing

Scoped CF and complete CFE preparation SHALL use the native addressing reference pair
when projecting the new display name of a retained value in a bound
flowchart. The prepared files SHALL preserve the submitted addressing
and other layout properties and SHALL be checked through whole export.

#### Scenario: Only the addressing value name changes

- **WHEN** a referenced item keeps its UUID and reference TypeId
- **AND** compilation returns the same native flowchart bytes
- **THEN** preparation retains the previous stream content and packed version

#### Scenario: The flowchart also has a layout edit

- **WHEN** the compiled flowchart reflects a legitimate separate edit
- **THEN** preparation includes the edited stream and verifies its retained addressing pair
