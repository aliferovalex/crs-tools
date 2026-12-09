## ADDED Requirements

### Requirement: Prepare addressed edits to existing managed forms from compiled CF

Addressed preparation SHALL accept a local `form_cf` for a changed whole
managed-form layout on a current retained form. It SHALL bind the donor
to the pinned source declaration, stream, parent registration and
configuration identity. It SHALL verify the final layout, BSL and references
without requiring a complete repository CF or an initialized baseline.

#### Scenario: An existing form retains its UUID while its layout changes

- **WHEN** a caller supplies a matching existing form, its addressed version, whole layout and compiled CF
- **THEN** the packet uses the exact verified native stream for the retained form

#### Scenario: A whole addressed form omits its module

- **WHEN** a caller submits a whole addressed layout without its module file
- **THEN** a verified donor contains empty module text

#### Scenario: An addressed packet edits and creates managed forms together

- **WHEN** a caller supplies a matching donor for a retained form and a newly registered form in the same addressed request
- **THEN** the packet uses both verified streams and verifies the new registration through the ordinary lifecycle
