## ADDED Requirements

### Requirement: Preserve named predefined identities during historical restoration

Historical restoration of whole declarations with named predefined values
SHALL verify the referenced item's identity from the historical snapshot
against the expected final owner and its predefined resource.

#### Scenario: An unchanged qualified name resolves to a different item

- **WHEN** a selected historical declaration references a predefined item
  and that name resolves to a different UUID at the pinned current head
- **THEN** restoring the declaration alone fails with a conflict
- **AND** no packet is published even if the historical and current selectors are identical

#### Scenario: Restore the declaration and its provider together

- **WHEN** the selection includes files that restore the historical predefined item
- **THEN** CRS accepts the restored reference when the whole compiled files and
  native graph also verify
- **AND** the declaration and item are restored through a single local packet
