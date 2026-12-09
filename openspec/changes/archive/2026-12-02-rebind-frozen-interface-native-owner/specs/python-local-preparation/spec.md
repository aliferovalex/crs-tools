## ADDED Requirements

### Requirement: Rebind frozen command interfaces with a native-only owner

CRS SHALL include a frozen command interface in verified same-name reference replacement even when that interface's owner has no XML declaration in the partial basis. It SHALL prove the owning path and stream against the source native graph. It SHALL use a temporary compiler declaration only as context and preserve the original object body when the owner's body is outside the change.

#### Scenario: Commands of a replacement catalog refer into a frozen subsystem interface

- **WHEN** a catalog's named commands get replacement UUIDs and the dependent subsystem's XML command interface is present only in the partial basis with a native-only subsystem owner
- **THEN** the packet contains the new command UUIDs in the interface stream and retains the original subsystem body
- **AND** reverse export and partial promotion preserve the qualified XML selectors and the working files remain absent
