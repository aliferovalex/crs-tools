## ADDED Requirements

### Requirement: Partial export distinguishes disk failure from compiler coverage

CRS SHALL reject an ibcmd-rs export report containing a disk-full diagnostic
before accepting its XML as a partial baseline. The previously published XML
baseline SHALL remain selected. CRS SHALL store a returned compiler report in
the candidate snapshot before validating coverage.

#### Scenario: An entry could not be written to disk

- **WHEN** ibcmd-rs reports an entry export failure caused by the operating system running out of space
- **THEN** workspace initialization returns the insufficient disk space error and retains the prior XML baseline

#### Scenario: Coverage validation fails after compilation

- **WHEN** ibcmd-rs returns a report and a later check rejects the candidate
- **THEN** the report remains available in the unpublished candidate directory
