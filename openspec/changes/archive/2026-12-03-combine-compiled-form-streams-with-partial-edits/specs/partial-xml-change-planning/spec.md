## ADDED Requirements

### Requirement: Combine supplied form streams with ordinary partial edits

CRS SHALL compose verified managed-form streams from `form_cf` with ordinary
edits to existing objects in one partial preparation. It SHALL compile the
ordinary edits against the verified source context without changing donor
records, preserve unselected records and versions, and verify the combined
target XML and BSL before binding the package.

#### Scenario: Compile related configuration and form edits

- **WHEN** a caller submits a managed-form layout with a matching `form_cf` and an unrelated existing declaration change
- **THEN** a single package contains both verified changes

#### Scenario: Ordinary edits need a bootstrap context

- **WHEN** the ordinary edits also require an ibcmd-rs bootstrap
- **THEN** binding recomputes that context from the ordinary inputs and independently verifies the donor form in the combined output

#### Scenario: An ordinary compiler result also changes a supplied form record

- **WHEN** the ordinary compiler changes a donor-selected record or its record version
- **THEN** preparation rejects the result before publishing a package
