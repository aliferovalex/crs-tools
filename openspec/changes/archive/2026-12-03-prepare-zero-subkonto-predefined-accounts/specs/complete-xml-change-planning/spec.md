## ADDED Requirements

### Requirement: Prepare changes to predefined accounts without subkonto

CRS SHALL prepare the verified whole predefined resource for charts with a zero subkonto limit. The compiled account properties and hierarchy SHALL survive the whole-file round trip, and the prepared native stream SHALL use the platform's Undefined subkonto values.

#### Scenario: Edit existing accounts without changing their chart

- **WHEN** a caller submits a valid Predefined.xml edit for a chart with zero subkonto
- **THEN** the package contains the requested account values and preserves account UUIDs
- **AND** a resource-only edit preserves the chart's native body
