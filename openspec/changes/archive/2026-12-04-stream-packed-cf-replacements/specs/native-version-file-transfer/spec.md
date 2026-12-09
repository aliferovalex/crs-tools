## ADDED Requirements

### Requirement: Stream unchanged packed records during CF replacement

The file-backed CF replacement SHALL write unchanged packed members in bounded chunks directly from the source container. It SHALL verify their declared sizes and packed digests and validate the finished target, without requiring a separate temporary file for each unchanged payload.

#### Scenario: An incremental update retains many existing records

- **WHEN** only a subset of records in a large CF must change
- **THEN** the unchanged packed records are streamed to the new container
- **AND** an unexpected source proof, record size, or finished target digest rejects that replacement
