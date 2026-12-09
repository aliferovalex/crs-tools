## ADDED Requirements

### Requirement: Prepare changes to recovered legacy constants

CRS SHALL prepare valid edits to a recovered legacy constant using ibcmd-rs while preserving its repository identity, original version and generated type UUIDs.

#### Scenario: A legacy constant property is edited

- **WHEN** the edited constant is compiled and verified
- **THEN** CRS prepares the edited native record and retains the original native version for preflight checks.
