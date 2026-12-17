## MODIFIED Requirements

### Requirement: Experimental XML conversion for earlier 8.3 builds

CRS SHALL select the 8.3.27 XML profile for 8.3 releases below 8.3.27 when a release selector is needed. CRS SHALL retain the configured build for repository access and package identity, enforce native and content checks, and document which read operations were verified separately from untested operations and releases. Use of earlier 8.3 builds remains at the user's own risk.

#### Scenario: An older repository supplies an object
- **WHEN** an object from a repository configured with a full 8.3.26 build is converted using a release selector
- **THEN** the compiler receives 8.3.27 and the repository binding retains the full 8.3.26 build
