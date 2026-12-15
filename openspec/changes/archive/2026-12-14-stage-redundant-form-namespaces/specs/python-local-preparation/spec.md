## ADDED Requirements

### Requirement: Preserve namespace scope in extension managed form retry inputs
When retrying a rejected extension form layout CRS SHALL remove only redundant namespace declarations whose prefix is already bound to the same URI at the immediate parent, and verify whole-file equivalence before use.

#### Scenario: An inherited prefix is declared again
- **WHEN** a managed form repeats the same prefix and URI on a nested element and the compiler rejects its representation
- **THEN** the temporary retry may omit the duplicate and SHALL leave the working XML intact

#### Scenario: A binding changes within a nested scope
- **WHEN** an element changes the URI, introduces a prefix or restores a binding shadowed by a parent
- **THEN** CRS SHALL preserve the declaration and any literal text resembling a namespace attribute
