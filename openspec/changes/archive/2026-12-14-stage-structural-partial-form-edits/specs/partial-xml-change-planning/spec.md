## ADDED Requirements

### Requirement: Stage managed form XML during partial structural bootstrap
CRS SHALL apply the existing equivalent XML staging to changed or projected managed layouts included in ordinary partial structural bootstrap, independently of conditional appearance edits.

#### Scenario: An external command rename accompanies a layout edit
- **WHEN** a partial structural change projects a renamed command onto a managed form with omitted layout properties
- **THEN** the compiler receives the equivalent staged whole XML with the independent user edit
- **AND** reverse export must match the complete target including its selectors without changing the submitted files

#### Scenario: The form is delivered by a separate verified stream
- **WHEN** a supplied form is excluded from ordinary bootstrap
- **THEN** staging SHALL NOT reintroduce the excluded files
