## ADDED Requirements

### Requirement: Prepare verified Configuration text properties without complete XML

The native root plan SHALL support before and after strings for Version, Vendor, NamePrefix, UpdateCatalogAddress and Comment in measured root layouts. The root collections query SHALL expose the current supported values. Addressed and partial preparation SHALL transfer only the verified native tokens produced by ibcmd-rs and preserve unrelated bytes.

#### Scenario: Edit root text and default references together

- **WHEN** a caller supplies a supported property edit with a matching before value
- **THEN** the packet contains the exact requested value and can include default references and registration edits
- **AND** the submitted configuration version code matches the resulting Version property

#### Scenario: Clear a property or reapply an edit

- **WHEN** a caller supplies an empty after string
- **THEN** the resulting property is empty
- **AND** a repeated already-applied edit remains a no-op

#### Scenario: Reject stale or unsupported property edits

- **WHEN** the current state differs from both values or the name or layout is unsupported
- **THEN** preparation refuses to publish a packet

### Requirement: Verify independently received Configuration text changes

Partial baseline advancement SHALL accept independently received changes to verified Configuration text properties only if all changed native root bytes are explained by supported edits.

#### Scenario: Confirm an incoming text edit alongside an approved submission

- **WHEN** the roots and graph are verified, and the incoming root changes only supported fields
- **THEN** baseline advancement records the before and after values
- **AND** its submitted objects still match their exact receipts
