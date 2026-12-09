## ADDED Requirements

### Requirement: Prepare newly registered managed forms from compiled CF

CRS SHALL accept a selected whole managed form newly registered in a partial
workspace and use its verified native stream from `form_cf`. It SHALL validate
the donor configuration, form declaration, native registration and whole
target files before publishing the local package. Forms absent from the donor
SHALL remain on the ordinary preparation route.

#### Scenario: An existing owner receives a form with native layout settings

- **WHEN** the caller submits the parent's complete registration, the new form's identity and files, and a matching native configuration
- **THEN** the package creates the form with the exact donor stream under the requested parent

#### Scenario: The donor used a different registration or declaration

- **WHEN** a donor-selected new form is registered under a different owner or its declaration or whole layout differs from the submitted form
- **THEN** preparation rejects that donor before publishing the package
