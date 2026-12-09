## ADDED Requirements

### Requirement: Retain verified parent resources while rebuilding changed child registrations

When partial preparation verifies a changed native child registration against
the whole declaration of a surviving parent, it SHALL recover missing
supported unchanged resources of that parent from their verified frozen
bindings. It SHALL preserve the native content and version of any stream
that is unaffected by the change.

#### Scenario: An existing child is replaced under the same name

- **GIVEN** the whole parent declaration remains byte-identical
- **WHEN** a child declaration with the same registered name supplies a different UUID
- **THEN** preparation can use the missing unchanged parent resources from the frozen baseline
- **AND** preparation leaves the editable workspace intact

#### Scenario: A missing companion fails frozen validation

- **WHEN** a required parent resource does not match the recorded frozen hash or ownership
- **THEN** preparation rejects the plan before compiling a native package
