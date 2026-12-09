## ADDED Requirements

### Requirement: Prepare verified existing form streams from a compiled CF

CRS SHALL accept an explicit local `form_cf` for current managed-form
layout edits on a partial XML baseline. It SHALL bind the selected form
owners and streams to the active baseline, require matching owner
definitions in the supplied CF, and verify the full submitted layout and BSL
through readback on the baseline platform. Unselected records and owners
SHALL remain sourced from the active baseline.

#### Scenario: Compile a visibility edit through a supplied native CF

- **WHEN** a managed form whose input field visibility is unsupported by the ibcmd-rs writer is supplied as whole XML together with a CF containing that layout
- **THEN** preparation can create an ordinary partial package with the verified form stream while retaining all unrelated baseline records

#### Scenario: The donor contains different form contents

- **WHEN** the donor owner definition or the full exported layout or BSL does not match the verified owner or requested files
- **THEN** CRS rejects the preparation before publishing a package
