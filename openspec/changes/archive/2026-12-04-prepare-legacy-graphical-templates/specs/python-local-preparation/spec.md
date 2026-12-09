## ADDED Requirements

### Requirement: Prepare whole graphical templates with witnessed legacy fields

CRS SHALL prepare whole graphical templates with decoration shapes File, Folder and Ellipse and the witnessed connection line group number 1. CRS SHALL check the restored fields against the declared template UUID and the native item ID, name, kind and projected value. CRS SHALL retain full reverse-export verification of XML and pictures.

#### Scenario: An existing whole template contains a witnessed shape or group

- **WHEN** the template XML or its validated picture companions are submitted for addressed, partial or complete preparation
- **THEN** CRS compiles the target bundle with ibcmd-rs, restores each witnessed value, and verifies the whole result before including the changed native stream in the packet

#### Scenario: A witnessed field cannot be bound to the compiled template

- **WHEN** the template stream, native item identity or projected field cannot be verified
- **THEN** CRS rejects the preparation before assembling a packet
