## ADDED Requirements

### Requirement: Preserve predefined route addressing during historical restoration

Historical restoration of a business-process route SHALL verify predefined
addressing identities in its whole Flowchart.xml from the pinned snapshots.

#### Scenario: An addressing name now refers to a different item

- **WHEN** a selected historical route uses a predefined addressing value
  whose qualified name has been reused for a different UUID
- **THEN** preparation refuses to publish a packet for the route alone
- **AND** a joint restoration with the referenced owner can restore the
  historical addressing value after whole-file and native graph verification
