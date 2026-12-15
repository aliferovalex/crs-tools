## ADDED Requirements

### Requirement: Prepare adopted XDTO packages in CFE

CRS SHALL prepare a verified adopted XDTO package from a native target CFE.
When reverse export requires a temporary projection, CRS SHALL preserve the
original adoption binding, namespace and schema bytes in the prepared packet.

#### Scenario: An extension creates a service with an adopted XDTO package

- **WHEN** a whole target adds a service and its adopted XDTO package with a verified namespace
- **THEN** the packet registers both objects and records the service's dependency on the local adoption
- **AND** the inherited schema needs no local stream, while a supplied local schema is verified and preserved.

#### Scenario: The extension removes the adoption

- **WHEN** the verified target removes the adopted package and its remaining consumers
- **THEN** the packet retires the adopted identity and any local stream
- **AND** CRS rejects a target that retains a reference to the removed package.
