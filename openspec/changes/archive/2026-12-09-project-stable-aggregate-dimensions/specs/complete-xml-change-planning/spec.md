## ADDED Requirements

### Requirement: Preserve verified accumulation aggregate dimension names

Complete CF preparation SHALL project the new name of a retained aggregate dimension when the source register declaration and native aggregate stream confirm its UUID. It SHALL preserve native aggregate content when only a referenced name changes.

#### Scenario: An aggregate period changes with the dimension name

- **WHEN** a whole aggregate resource retains the former name of a dimension whose UUID is unchanged
- **THEN** preparation uses the current name and verifies the independent aggregate edit
