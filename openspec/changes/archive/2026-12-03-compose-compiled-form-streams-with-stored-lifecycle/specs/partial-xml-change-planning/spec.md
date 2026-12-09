## ADDED Requirements

### Requirement: Compose supplied form streams with stored-object lifecycle changes

CRS SHALL accept a verified native stream for an existing managed form from
`form_cf` in the same partial preparation as stored-object creation and
removal. It SHALL preserve the compiled registrations, validate whole target
files and their references, and bind the selected form to the current source
snapshot before publishing a package.

#### Scenario: An existing form changes while other objects are created and removed

- **WHEN** a caller supplies whole target form files, matching `form_cf`, and updated collections for creating and removing stored objects
- **THEN** the package contains the verified changed form stream and both lifecycle actions

#### Scenario: The chosen donor cannot provide the requested form

- **WHEN** the donor has a different configuration root, form owner declaration, layout or BSL
- **THEN** CRS rejects the preparation before publishing a package
