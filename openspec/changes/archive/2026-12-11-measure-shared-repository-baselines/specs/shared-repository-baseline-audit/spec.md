## ADDED Requirements

### Requirement: Preserve independent snapshot provenance in shared Git storage

Each source reference in a shared Git repository SHALL identify one independently pinned 1C repository by selected endpoint, repository identity and revision. A review worktree SHALL resolve to the recorded snapshot commit. Published partial snapshots SHALL retain their export coverage status.

#### Scenario: Two profiles share one Git object database

- **WHEN** snapshots from two repositories are published in one bare Git repository
- **THEN** each source reference records its own repository identity and revision
- **AND** each worktree opens its corresponding commit independently of subsequent source reference updates.

### Requirement: Measure native reuse from verified evidence

The audit SHALL distinguish verified reusable records, candidates with matching repository tokens, and records requiring a target read. It SHALL state the scope and report packed byte totals where sizes are known. It SHALL perform read operations only against the 1C repositories.

#### Scenario: A native stream and object body have matching tokens

- **WHEN** an independently pinned target advertises a supported packed content hash matching the cached stream and its owner is verified
- **THEN** the audit counts that stream as reusable
- **AND** a matching object token without byte evidence is counted as a candidate.

#### Scenario: Cloned revision 5 repositories have equal UUID version tokens

- **WHEN** independently pinned repositories share a repository UUID and advertise equal revision 5 tokens for bodies or streams
- **THEN** the audit counts those entries as candidates rather than byte-verified reuse
- **AND** the source references identify each clone by its own endpoint and pinned revision.
