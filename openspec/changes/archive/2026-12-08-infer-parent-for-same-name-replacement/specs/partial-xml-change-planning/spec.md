## ADDED Requirements

### Requirement: Infer an unchanged verified parent for a same-name child replacement

When a partial workspace replaces the declaration at an existing canonical
path with a different UUID and the same class and registered name, preparation
SHALL be able to use the verified frozen declaration of its existing parent
if the editable workspace omits that parent. It SHALL validate the original
registration and apply the existing replacement and dependency checks.

#### Scenario: An existing child declaration is replaced without submitting its parent

- **GIVEN** the baseline verifies the whole parent declaration and the existing child registration
- **WHEN** a caller supplies a new UUID at the same path with the same class and name
- **THEN** the plan replaces the registered UUID in its original collection without creating workspace files
- **AND** all other registrations and unaffected native resource versions are preserved

#### Scenario: The candidate no longer matches the original path, name or class

- **WHEN** the proposed child no longer describes the original registered name and class at the same path
- **THEN** an unchanged frozen parent SHALL NOT authorize the change as a same-name replacement
