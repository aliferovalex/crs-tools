## ADDED Requirements

### Requirement: Rebind root-owned common forms during scoped replacements

When preparing a complete XML workspace, CRS SHALL use ordinary scoped compilation for root-owned common form layouts that need rebinding after replacement of a registered object.

#### Scenario: An indexed load leaves the common form unchanged

- **WHEN** a UUID replacement invalidates a retained common form's native references and indexed load omits its declaration
- **THEN** CRS compiles the necessary declaration and layout in the ordinary scoped compiler and verifies the updated references before preparing the packet.
