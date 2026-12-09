## ADDED Requirements

### Requirement: Rename an own extension common form with its UUID

CRS SHALL prepare renaming an own CommonForm in a CFE using the verified original UUID and root owner. CRS SHALL match relocated XML and BSL files to the same native form, verify the final export, and write the new name to the body and repository descriptor.

#### Scenario: An own common form is renamed without an edit to its form stream

- **WHEN** the complete CFE source tree renames the form and keeps its UUID and form content
- **THEN** the packet changes the verified name of the existing form
- **AND** the existing UUID and packed form stream retain their versions
- **AND** root registration by the same UUID preserves the root body when its remaining native content is unchanged

#### Scenario: The rename includes an edit to the form layout

- **WHEN** the complete source tree renames the form and changes its layout
- **THEN** CRS verifies the edited layout and prepares the changed stream for the same form UUID
- **AND** measured native panels and other verified retained records are preserved
