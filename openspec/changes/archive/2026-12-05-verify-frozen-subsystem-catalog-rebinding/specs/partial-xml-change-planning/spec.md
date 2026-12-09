## ADDED Requirements

### Requirement: Rebind frozen subsystem Content when replacing a catalog under the same name

Partial preparation SHALL include a readable subsystem's updated native body when the pinned basis verifies its whole declaration and the original native Content refers to a catalog being replaced at the same qualified path. Review SHALL identify the affected subsystem and retired reference. Promoting this change SHALL preserve the sparse working directory when the subsystem XML was absent.

#### Scenario: The subsystem declaration is available only in the pinned basis

- **WHEN** a caller removes a catalog and creates its replacement under the same name without materializing the dependent subsystem
- **THEN** the packet includes the subsystem with a dependency on the new catalog UUID and without the retired UUID
- **AND** promotion leaves the subsystem declaration absent from the working directory
