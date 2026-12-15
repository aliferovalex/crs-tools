## ADDED Requirements

### Requirement: Prepare native CFE adoption of a catalog and a dependent data composition schema

CRS SHALL preserve a verified native adopted declaration without the form owner marker when the declaration contains only the base binding and has no local forms or assignments. It SHALL verify the dependent resource against the adopted catalog identity.

#### Scenario: An adopted catalog and its dependent schema are first registered together

- **WHEN** complete CFE XML and the verified native target add a catalog without local forms and a schema using its reference type
- **THEN** the packet registers both objects and the schema resource with the correct catalog dependency
- **AND** the inherited native values and the base UUID of the catalog are preserved

#### Scenario: The form owner marker is absent on a declaration with local forms

- **WHEN** an adopted native declaration has registered local forms but lacks the required form owner marker
- **THEN** preparation refuses to produce a packet
