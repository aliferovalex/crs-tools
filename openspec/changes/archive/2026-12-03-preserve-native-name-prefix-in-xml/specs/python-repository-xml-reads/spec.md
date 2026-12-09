## ADDED Requirements

### Requirement: Read the platform configuration name prefix in XML

CRS SHALL preserve a verified native Configuration NamePrefix in the XML declaration delivered to the caller. A temporary compiler representation SHALL remain separate from the authenticated native CF and its public digests.

#### Scenario: Export a configuration with a populated prefix

- **WHEN** a caller exports Configuration XML for a supported native layout and the root has a nonempty prefix
- **THEN** the exported declaration has the same root UUID and prefix as the native root
- **AND** the original CF and its record versions remain unchanged
