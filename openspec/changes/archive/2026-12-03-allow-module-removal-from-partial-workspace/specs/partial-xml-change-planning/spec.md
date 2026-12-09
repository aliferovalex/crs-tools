## ADDED Requirements

### Requirement: Apply standalone module removals from a partial workspace

The partial workspace lifecycle SHALL accept versioned standalone module
paths in the same removal manifest as supported root resources. It SHALL
use the verified basis to resolve the owners and streams and request matching
current snapshots before preparing a packet.

#### Scenario: Mixed removals from a sparse working directory

- **WHEN** a caller supplies a supported root resource and a non-root standalone module for removal
- **THEN** the preparation emits one reviewed packet and preserves unrelated source versions
- **AND** an owner with only a removal is allowed to remain sparse

#### Scenario: Advance the partial basis

- **WHEN** packet readback verifies and advances the basis
- **THEN** the updated basis and clean working files reflect the removed streams
- **AND** the same manifest is a no-op while the removed streams stay absent and the paths still resolve to their owners

#### Scenario: An owner path is retired in the same submission

- **WHEN** the verified packet removes or renames a module's owner as well as removing the module
- **THEN** it handles the module deletion within the same lifecycle
- **AND** advancement retires the applied control with the same hash guard used for obsolete working files

#### Scenario: Reject changed or ambiguous inputs

- **WHEN** a path is ambiguous or invalid, a stream version differs, or supplied resource files conflict with removal
- **THEN** preparation fails without publishing a packet
