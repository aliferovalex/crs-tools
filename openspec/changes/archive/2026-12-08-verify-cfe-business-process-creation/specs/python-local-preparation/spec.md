## ADDED Requirements

### Requirement: Prepare creation of a CFE business process with its route map

CRS SHALL prepare a new business process and its complete route map through the
standard CFE creation route. The route SHALL reconcile native dependencies on
objects from the source CFE and from the same package.

#### Scenario: A business process and its referenced task are created in a CFE

- **WHEN** a complete CFE export adds a business process, its route map and the referenced task
- **AND** the route map uses a predefined addressing value from a retained catalog
- **THEN** the packet registers both objects at the root and adds their bodies and the verified map stream
- **AND** the version of the map stream matches the SHA-1 of its packed bytes
- **AND** the plan captures the root while preserving the identities and versions of retained references
