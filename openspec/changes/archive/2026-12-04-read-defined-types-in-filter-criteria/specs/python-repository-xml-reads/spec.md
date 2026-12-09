## ADDED Requirements

### Requirement: Read verified defined types in filter criteria

CRS SHALL preserve defined type sets in FilterCriterion XML when a verified registered DefinedType binds their native TypeId and the exporter supports the remaining declaration.

#### Scenario: An exporter rejects a resolved defined type

- **WHEN** a scoped or indexed export omits the criterion because of its type pattern
- **THEN** CRS verifies the rest of the declaration through the compiler and restores the defined type sets using their original TypeIds.
- **AND** CRS retains the original native version bindings.
