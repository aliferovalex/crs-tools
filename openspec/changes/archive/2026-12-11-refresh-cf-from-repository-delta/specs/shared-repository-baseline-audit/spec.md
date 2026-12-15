## ADDED Requirements

### Requirement: Refresh an existing CF from version-relative repository metadata

The CLI SHALL use the native cache's pinned revision as a nonzero updateInfo base after verifying it belongs to the target history. It SHALL preserve the existing cache checks, apply the returned descriptor changes and explicit removals, and address only the required native records. It SHALL preserve the published generation if provenance or payload verification fails.

#### Scenario: An existing CF cache advances to a later revision

- **WHEN** the server identifies the pinned target and provides changed metadata relative to the verified base
- **THEN** the CLI uses that metadata to plan and verify the addressed payloads without requesting the complete graph
- **AND** unchanged records are retained and explicitly deleted records are excluded.

#### Scenario: Verification without publishing a generation

- **WHEN** a caller requests plan-only delta refresh
- **THEN** the CLI checks the same inventory and required payloads
- **AND** returns the verified selection without publishing a CF.

#### Scenario: The cache revision is absent from the target history

- **WHEN** the target does not contain the cached starting revision
- **THEN** the CLI reports the mismatch before requesting updateInfo and preserves the local cache.
