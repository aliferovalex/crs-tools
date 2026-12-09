## ADDED Requirements

### Requirement: Prepare complete XML changes with verified compiled form streams

Complete preparation SHALL accept a local `form_cf` for selected retained
or newly registered managed forms. CRS SHALL verify their identity,
declarations, native registrations and modules, then use the exact form
streams in the final complete target. It SHALL verify the complete target
export and its repository graph before publishing a package.

#### Scenario: An existing whole layout and an ordinary declaration change together

- **WHEN** a caller supplies a matching compiled form and a separate change in complete XML
- **THEN** the complete packet contains the exact selected stream and the ordinary change

#### Scenario: A new managed form uses its compiled layout

- **WHEN** the donor contains a whole target form under the newly submitted UUID and parent registration
- **THEN** CRS verifies the new declaration and registration and includes the donor stream in the creation

#### Scenario: An otherwise matching donor has stale form content

- **WHEN** a donor with the correct form identity exports a different layout or module
- **THEN** complete preparation rejects the donor before publishing a package
