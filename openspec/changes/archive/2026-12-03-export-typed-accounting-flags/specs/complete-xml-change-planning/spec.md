## ADDED Requirements

### Requirement: Verify placements of typed accounting flags

CRS SHALL use the native chart body emitted by the compiler and support preparation of verified whole XML changes containing typed accounting flags. The result SHALL be checked against the whole intended chart declaration and the applicable native type and identity checks.

#### Scenario: Prepare a chart and form using typed flags

- **WHEN** valid XML declares typed flags in both scopes and a managed form binds to those flags
- **THEN** preparation can retain the chart's native flag types, ownership and UUID bindings in the packet
- **AND** the reverse export compares the whole chart and form declarations
