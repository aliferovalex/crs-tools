## ADDED Requirements

### Requirement: Preserve measured empty implicit form panels

CRS SHALL preserve present empty implicit form command panels when preparing a change through a temporary compiler projection. CRS SHALL match panel presence, native identity and tuple shape and verify the whole final XML.

#### Scenario: An extension form with measured implicit panels is edited

- **WHEN** ibcmd-rs cannot read a revision 59 form with measured empty panels
- **THEN** CRS can prepare supported edits using the temporary form projection
- **AND** CRS restores the exact implicit panels in the changed native stream
- **AND** CRS verifies the requested form and unchanged non-form files before completing the package
