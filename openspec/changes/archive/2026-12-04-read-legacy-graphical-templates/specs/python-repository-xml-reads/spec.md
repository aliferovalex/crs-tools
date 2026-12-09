## ADDED Requirements

### Requirement: Preserve witnessed legacy graphical template properties

CRS SHALL preserve verified legacy decoration shapes and line groups in whole graphical template XML. CRS SHALL bind the template and its picture companions to the original native stream and version.

#### Scenario: The compiler rejects a graphical template with witnessed values

- **WHEN** a GraphicalSchema template has a witnessed decoration shape or a witnessed line group
- **THEN** CRS exports the template and its picture companions through ibcmd-rs and restores the original value at the matching XML item

#### Scenario: The exported asset differs from the native template identity

- **WHEN** the native declaration, projected item identity or property, or the companion path cannot be verified
- **THEN** CRS SHALL preserve the export failure for that asset
