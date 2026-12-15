## ADDED Requirements

### Requirement: Review files of replaced stored objects by verified owner
The preparation review SHALL report deletion followed by creation at a shared file path when the verified source owner is removed and a new object owns the target, including byte-identical companions. This SHALL NOT imply deleting the physical target.

#### Scenario: An object keeps its name and changes identity
- **WHEN** a CF or CFE preparation proves a new UUID replaces a removed object and both own the same declaration and resource paths
- **THEN** the review shows each proven replacement separately from ordinary edits and the native records retain their own identities

#### Scenario: Sparse evidence and retained identities
- **WHEN** a partial or addressed preparation has no source binding for a target resource or the same UUID moves to another path
- **THEN** it does not infer a replacement from the name alone or request an extra stream to construct a deletion
