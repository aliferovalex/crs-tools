## ADDED Requirements

### Requirement: Prepare CFE adoption of a catalog and a renamed base document

CRS SHALL prepare a new adopted catalog through the same verified root
registration and base UUID binding used for an adopted document.

#### Scenario: An extension adopts a catalog and a renamed base document in one change

- **WHEN** a complete CFE export adds an adopted catalog and an adopted document under its current base name
- **AND** their native bodies and XML declarations bind to distinct base UUIDs
- **THEN** the packet registers both extension objects at the root and preserves both base UUID bindings
- **AND** the document uses its declared new name and the plan captures the existing CFE root
