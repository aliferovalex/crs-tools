## ADDED Requirements

### Requirement: Compile first HTTP and web service adoption from complete extension XML

CRS SHALL prepare first adoption of an HTTP or web service with an inherited
declaration when a supplied main CF verifies its provider registration.
The resulting service SHALL preserve the requested UUID and binding.
A selected module override SHALL use the normal verified BSL stream route.

#### Scenario: An inherited service is first adopted

- **WHEN** a complete extension XML tree adopts a service whose class, UUID
  and name are confirmed by the main CF
- **THEN** the packet registers that adopted service and includes an
  override stream only when the declaration and file request one

#### Scenario: The main configuration does not supply the named provider

- **WHEN** the binding refers to a different or unregistered provider
- **THEN** preparation refuses to publish the packet
