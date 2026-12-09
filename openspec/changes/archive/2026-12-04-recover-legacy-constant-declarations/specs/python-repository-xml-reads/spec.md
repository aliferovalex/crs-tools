## ADDED Requirements

### Requirement: Read witnessed legacy constant declarations

CRS SHALL recover the complete XML of a verified legacy constant whose generated ValueKey IDs are implicit, using the original object UUID and retaining the original native version binding.

#### Scenario: The compiler omits a witnessed legacy constant

- **WHEN** ibcmd-rs reports an opaque constant and its native layout matches the verified legacy shape
- **THEN** CRS exports the declaration with the original properties and value type, stored Manager and ValueManager IDs, and Designer-compatible ValueKey IDs.

#### Scenario: The legacy declaration has an unrecognized structure

- **WHEN** a constant does not match the verified layout
- **THEN** CRS retains the original export diagnostic without creating a declaration.
