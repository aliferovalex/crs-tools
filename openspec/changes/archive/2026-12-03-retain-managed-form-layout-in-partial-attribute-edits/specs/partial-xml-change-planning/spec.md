## ADDED Requirements

### Requirement: Partial attribute edits retain an existing managed layout

When a partial XML edit changes the attribute table of an existing managed
form and its whole XML outside that table is unchanged, CRS SHALL be able
to use an ibcmd-rs compiled attribute table while preserving the original
native visual layout. It SHALL preserve native BSL if the BSL was unchanged
and apply a verified replacement otherwise. The result SHALL pass whole form
readback and ordinary partial package checks.

#### Scenario: An existing PVR form uses a native calculation-table control

- **WHEN** ibcmd-rs cannot rebuild that unchanged control during ordinary compilation
- **THEN** the attribute-only layout edit can be prepared from the partial XML baseline with verified unchanged control bytes

#### Scenario: The caller also edits the visual layout

- **WHEN** submitted XML changes a visual element along with the attribute table
- **THEN** the attribute projection is ineligible and normal full-layout verification applies
