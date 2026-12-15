## ADDED Requirements

### Requirement: Prepare verified rights of an existing adopted extension role

The complete CFE preparation route SHALL accept whole rights changes of an existing adopted role when a verified target CFE exports the requested rights and both declarations match the same base role UUID in native storage. CRS SHALL interpret the inherited state only in a native adopted role stream and SHALL reject changes to hidden right states that cannot be verified through reverse export.

#### Scenario: An explicit allow becomes inherited

- **WHEN** the verified target CFE changes an existing adopted role from explicit allow to inherited and its complete rights export matches the target XML
- **THEN** the packet contains the changed rights stream, preserves the role binding and unrelated rights, and verifies its graph dependencies

#### Scenario: A hidden right state changes

- **WHEN** a donor silently changes an explicit denial which the current rights export cannot distinguish from inheritance
- **THEN** preparation refuses to publish a packet
