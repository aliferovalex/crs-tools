## ADDED Requirements

### Requirement: Resolve configuration version from a registered extension root

When a packet leaves the configuration root unchanged, CRS SHALL resolve
the configuration version from its verified native snapshot. For a known
extension property envelope with a counted registration block, it SHALL
validate the common identity, registration count, UUID pairs and terminator
before reading the string version.

#### Scenario: An extension module is ready for placement

- **WHEN** a module-only packet uses a valid extension root with a counted registration block
- **THEN** the placement plan records the version string from the native root through the ordinary inspection path

#### Scenario: The root identity or registration block does not match

- **WHEN** the root UUID, common identity, registration block, or version type is invalid
- **THEN** CRS rejects the inspection before issuing an approved plan
