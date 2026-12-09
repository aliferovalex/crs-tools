## ADDED Requirements

### Requirement: Preserve witnessed legacy planner data

CRS SHALL preserve verified settings, callbacks and user visibility in whole managed-form XML.

#### Scenario: An older form contains explicit per-role visibility

- **WHEN** the original stream proves common and role-specific visibility
- **THEN** CRS verifies each named XML role against its original UUID and retains all native flags

#### Scenario: The compiler omits witnessed planner data

- **WHEN** the original stream proves calendar style, planner properties, named callbacks or the supported planner behavior
- **THEN** CRS restores that exact data at the matching XML owner and binds the whole export to the original form stream
