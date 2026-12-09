## ADDED Requirements

### Requirement: Preserve the native layout during a complete form-module edit

CRS SHALL be able to compile bound embedded BSL edits through a scoped indexed input when the native form layout is not edited. CRS SHALL verify that the compiler changes only the module slot and keeps unrelated native records and versions. The existing native form relations may be retained after proving the form declaration, parent declaration and referenced native declarations are unchanged. A change to that context requires normal final form verification.

#### Scenario: An existing PVR form keeps its standard row number binding

- **WHEN** a module-only edit targets a managed calculation-plan form with a retained `LineNumber` binding
- **THEN** the packet contains the new BSL and the exact original native layout and registration
- **AND** reverse export and graph verification still apply to the assembled package

#### Scenario: A form module is cleared with other scoped edits

- **WHEN** a complete change clears the existing BSL and changes a root property or a calculation resource independently
- **THEN** CRS can combine the scoped edits while preserving the original native form layout and the verified other records

#### Scenario: A second form changes its layout in the same package

- **WHEN** a complete change edits one form module and changes the layout of another form
- **THEN** the module slot update and the rebuilt layout can be composed in one candidate with both original owning declarations
- **AND** the final export and native graph are verified together
