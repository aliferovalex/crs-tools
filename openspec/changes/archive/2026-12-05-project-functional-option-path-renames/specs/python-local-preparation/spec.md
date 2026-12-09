## ADDED Requirements

### Requirement: Addressed preparation projects retained functional option paths

Addressed preparation SHALL update retained paths in functional options and their parameters when the referenced metadata keeps its UUID. It SHALL verify each path against its source native property and preserve explicit edits in the whole target declaration.

#### Scenario: A functional option field is renamed alongside a comment edit

- **WHEN** an option or parameter still names a formerly exported object or field and an independent property is edited
- **THEN** the packet keeps that property's edit and the original metadata reference UUID while the effective XML shows the current path

#### Scenario: A new path was explicitly submitted

- **WHEN** a caller selects another valid object or field
- **THEN** the explicit target path remains unchanged by the projection
