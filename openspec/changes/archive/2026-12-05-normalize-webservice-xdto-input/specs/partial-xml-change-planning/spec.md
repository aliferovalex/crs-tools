## ADDED Requirements

### Requirement: Stored partial XML preparation accepts equivalent WebService XDTO input

Stored partial XML preparation SHALL accept equivalent QName aliases for the typed items of WebService.XDTOPackages and preserve their namespace identities. Verification SHALL compare the native reference and namespace lists separately while preserving all values and relative order inside each list.

#### Scenario: An editor changes prefixes or interleaves the two lists

- **WHEN** XDTOPackages references and namespace strings use equivalent XML prefixes or appear interleaved
- **THEN** the compiler receives its lexical type spellings and the exported service still passes whole declaration verification

#### Scenario: The caller edits a list value or its position

- **WHEN** the caller changes a package, namespace or relative position within one group
- **THEN** verification requires the result to reproduce that change
