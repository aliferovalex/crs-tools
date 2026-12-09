## ADDED Requirements

### Requirement: Read verified legacy managed form control layouts

When a native managed form uses the measured revision 55 layout with a counted sequence of supported legacy fields, CRS SHALL recover missing layout data through a temporary stock compiler projection. Recovery SHALL preserve the original CF and BSL and SHALL verify the ordered native field IDs and names before publishing the XML.

#### Scenario: Recover a whole form from a native source

- **WHEN** ibcmd-rs exports a legacy managed form without its native root controls
- **THEN** the recovered XML matches the source form's native control identities and retains the original form version
- **AND** an export index remains bound to the original CF

#### Scenario: Unproven projected output

- **WHEN** the projection changes control identities or leaves a picture UUID without a qualified reference
- **THEN** the projection SHALL NOT be published as a verified whole form
