## ADDED Requirements

### Requirement: Experimental XML conversion for earlier 8.3 builds

CRS SHALL select the 8.3.27 XML profile for 8.3 releases below 8.3.27 when a release selector is needed. CRS SHALL retain the configured build for repository access and package identity, enforce native and content checks, and document that this compatibility is untested and used at the user's own risk.

#### Scenario: An older repository supplies an object
- **WHEN** an object from a repository configured with a full 8.3.26 build is converted using a release selector
- **THEN** the compiler receives 8.3.27 and the repository binding retains the full 8.3.26 build

## MODIFIED Requirements

### Requirement: Preserve exact compiler platform selection for extension CFE

The extension compiler and export SHALL try the specified platform build first. A release selector SHALL be used only when ibcmd-rs rejects the exact build as unknown before processing the configuration or explicitly reports that the earlier 8.3 build has no supported XML profile during argument parsing.

#### Scenario: An exact build exports a field omitted by a release selector

- **WHEN** ibcmd-rs accepts the platform build and the complete CFE export includes the field
- **THEN** the CFE preparation retains that export behavior and verifies the whole requested tree

#### Scenario: A known earlier build lacks an XML profile

- **WHEN** ibcmd-rs rejects the earlier 8.3 build at argument parsing because its XML profile is unsupported
- **THEN** CRS may retry once with 8.3.27 and SHALL NOT retry content errors as platform selection failures
