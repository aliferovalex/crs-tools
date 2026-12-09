## ADDED Requirements

### Requirement: Preserve the layout of a namespace-prefixed managed form

For scoped branch bootstrap of a managed form in format 2.21, CRS SHALL use an unprefixed `Form` root when `WindowOpeningMode` or `Group` is omitted and the default namespace can represent the same complete form. CRS SHALL verify the staged XML against the original, preserve the original bytes and require the compiled candidate to reproduce the complete requested resource.

#### Scenario: An 8.5.1 managed form omits window mode and grouping

- **WHEN** a managed form has a namespace prefix on its root and omits the window opening mode and grouping
- **THEN** the supported scoped compilation path preserves the omission and uses the same native layout as it would for the equivalent default namespace spelling
- **AND** an output with different properties still fails the whole-form verification
