## ADDED Requirements

### Requirement: Export a historical repository version to CF

The CLI and MCP SHALL save a repository version identified by a committed version number to a new local CF file through the file-backed native transport. They SHALL verify the selected number and UUID against the server response and verify the archive configuration root before publishing the CF. The operation SHALL leave the repository unchanged.

#### Scenario: Export a prior version

- **WHEN** a caller supplies a known version number and the path of a new CF file
- **THEN** the resulting configuration contains the bodies and streams from the requested version and the output reports its path and SHA-256

#### Scenario: Different version or existing destination

- **WHEN** the server returns a different version or the local destination already exists
- **THEN** the command fails without overwriting an existing file or publishing an unverified CF
