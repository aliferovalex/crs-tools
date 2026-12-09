## ADDED Requirements

### Requirement: Rebuild an existing addressed form after an overlay mismatch

CRS SHALL stage submitted modified form XML with whole-file verification when preparing it through an addressed rebuild. If an existing-record overlay does not reproduce only the selected changed form layouts, CRS SHALL keep the source snapshot fixed and may prepare the same target through an addressed rebuild. A package SHALL be produced only after verifying the complete target and the final native graph.

#### Scenario: An existing form adds a Boolean attribute

- **WHEN** the overlay returns a candidate that omits an attribute requested in the changed form XML
- **THEN** the addressed rebuild can produce a package that preserves the attribute, original form declaration and unrelated resources
- **AND** the submitted XML is used for the final reverse-export check

#### Scenario: An addressed group edits the configuration and a managed form

- **WHEN** verification rejects an overlay for a group containing a changed form and a configuration property
- **THEN** the addressed rebuild can preserve both requested edits in the same package
- **AND** the rebuilt layout uses the same whole-file and reference checks as a single-form addressed edit

#### Scenario: An existing form adds a reference from prefixed XML

- **WHEN** the submitted form has a prefixed XML 2.21 root and adds a reference requiring an addressed rebuild
- **THEN** the staged XML preserves both the new reference type and the omission of `WindowOpeningMode` and `Group` in the final compiled form
