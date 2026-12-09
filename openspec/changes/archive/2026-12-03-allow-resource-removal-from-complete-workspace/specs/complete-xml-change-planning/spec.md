## ADDED Requirements

### Requirement: Apply standalone module and root resource removals from a complete workspace

Complete XML preparation SHALL accept a versioned removal manifest with
supported root resources and standalone modules. It SHALL preserve the
manifest in the planning fingerprint and exclude it from the application
XML sent to the compiler and stored in the frozen baseline.

#### Scenario: Compile one complete submission with mixed deletions

- **WHEN** a caller supplies a supported root resource and a standalone module with their current stream versions
- **THEN** one packet removes both streams and includes any other verified XML changes
- **AND** inverse export verifies the complete target and the removal of both selected native records

#### Scenario: An empty module has no BSL representation

- **WHEN** the current native module and version are verified and the complete XML has no file for its empty contents
- **THEN** the explicit removal still produces the native delta
- **AND** the inverse export preserves the rest of the configuration

#### Scenario: Reject invalid or competing inputs

- **WHEN** a version changes or a local file supplies competing content for a removed stream
- **THEN** preparation fails before publishing a packet

#### Scenario: Advance a complete workspace from the verified receipt

- **WHEN** native readback confirms all packet changes
- **THEN** the complete baseline omits the removed assets and the control file
- **AND** cleanup removes the applied control and obsolete files after checking their reviewed hashes
