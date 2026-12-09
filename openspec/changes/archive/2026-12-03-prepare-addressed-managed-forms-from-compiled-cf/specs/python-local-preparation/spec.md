## ADDED Requirements

### Requirement: Prepare addressed creation of managed forms from compiled CF

Addressed preparation SHALL accept a local `form_cf` to supply a new managed
form's native stream. It SHALL validate the selected owner version, complete
form declaration, donor configuration and registration, and the final
layout, BSL and native references. It SHALL use addressed snapshots and
SHALL NOT require an initialized or downloaded complete repository CF.

#### Scenario: An addressed owner receives a form with native layout settings

- **WHEN** an addressed request supplies the owner version, new form files, parent registration and matching compiled donor
- **THEN** the local packet includes the exact new form stream with its verified repository ownership

#### Scenario: The donor differs from the addressed change

- **WHEN** the donor is foreign, its selected native form does not match the requested files or registration, or no submitted new form matches the donor
- **THEN** addressed preparation rejects the request before publishing a package
