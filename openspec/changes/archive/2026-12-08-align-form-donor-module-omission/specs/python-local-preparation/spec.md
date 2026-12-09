## MODIFIED Requirements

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

- **WHEN** a caller submits a whole addressed layout with `form_cf` and omits the prior `Module.bsl`
- **THEN** both the metadata-graph and scoped-snapshot routes SHALL require empty native BSL in the donor before packaging
- **AND** the review identifies deletion of the existing module

#### Scenario: An addressed packet edits and creates managed forms together

- **WHEN** a caller supplies a matching donor for a retained form and a newly registered form in the same addressed request
- **THEN** the packet uses both verified streams and verifies the new registration through the ordinary lifecycle

#### Scenario: Addressed donor preparation changes only a retained form stream

- **WHEN** the request addresses one existing managed form, supplies its whole layout and a verified donor, and leaves its declarations, registration and references unchanged
- **THEN** CRS SHALL establish the target identity and registration from bounded repository snapshots without downloading the full metadata graph
- **AND** the donor root UUID MAY differ when the selected native declaration, registration, service fields, references and final whole XML and BSL are verified
- **AND** the packet SHALL preserve the target object's body and send only its changed native form stream

#### Scenario: A donor changes fields outside the addressed edit

- **WHEN** the scoped donor contradicts the retained form's declaration, registration, native service fields, unchanged references or target export
- **THEN** CRS SHALL reject it before producing a placement package
