## ADDED Requirements

### Requirement: Complete XML preparation preserves XDTO package identities during renames

Complete XML preparation SHALL project a renamed XDTO package's current readable path in the verified WebService.XDTOPackages list when the source native list proves the package UUID. It SHALL preserve namespace and type bindings, explicit changes to the package selection, and independently submitted edits to the service.

#### Scenario: An XDTO package keeps its UUID

- **WHEN** a package is renamed and a submitted or retained web service declaration uses the old readable path for the same package UUID
- **THEN** the effective XML uses the current name and unchanged native service content stays reusable
- **AND** if the complete root declaration differs only by the verified registration names and its native UUID collections and other files are unchanged, the original root body and record version are preserved

#### Scenario: The caller edits the service alongside the rename

- **WHEN** the caller also changes a service property or explicitly selects another package
- **THEN** preparation preserves the independent change and compiles the service with the intended package selection
