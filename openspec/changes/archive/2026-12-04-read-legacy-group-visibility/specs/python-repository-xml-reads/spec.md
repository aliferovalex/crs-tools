## ADDED Requirements

### Requirement: Preserve witnessed group and field visibility properties

CRS SHALL preserve the native meaning of witnessed legacy group title and progress-bar visibility properties in whole managed-form XML.

#### Scenario: An older group is exported with a surplus title flag

- **WHEN** a witnessed revision 35 usual group would omit ShowTitle and the compiler emits a false property
- **THEN** CRS omits that property for the matching native group and retains other explicit title flags

#### Scenario: A legacy progress bar is hidden

- **WHEN** the matching native field has a witnessed false visibility flag and the compiler omits Visible
- **THEN** CRS includes Visible=false for that field and verifies the whole form using the original stream
