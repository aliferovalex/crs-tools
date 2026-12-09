## ADDED Requirements

### Requirement: Remove a root resource and a non-root module together

Addressed preparation SHALL accept a single versioned removal manifest
containing both a supported root resource and a standalone module owned by
another object. It SHALL verify each path and version against the coherent
source graph and emit one packet and review.

#### Scenario: Combine a root resource and module on a native root

- **WHEN** a caller uses the root as anchor and supplies both removals with no Configuration.xml
- **THEN** CRS preserves the native root body, removes both streams, and keeps other stream versions
- **AND** the same preparation works when the root declaration cannot be exported

#### Scenario: Submit the root declaration or its native collection plan

- **WHEN** a caller accompanies the two removals with a whole Configuration.xml or Configuration.Children.json
- **THEN** the packet also includes any verified root edits

#### Scenario: Refuse conflicting or stale inputs

- **WHEN** any stream version has changed, a submitted file replaces a stream selected for removal or a route cannot be verified
- **THEN** CRS rejects the preparation before publishing a packet
