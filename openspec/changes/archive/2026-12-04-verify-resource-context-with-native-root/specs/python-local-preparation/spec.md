## ADDED Requirements

### Requirement: Verify addressed resource dependencies with an opaque configuration root

When an addressed resource proof requires a compilation context and lacks a readable Configuration.xml, CRS SHALL use the bounded context built from the verified native root. CRS SHALL still prove source resource values and final references.

#### Scenario: An addressed native collection edit creates a calculation plan with an existing provider

- **WHEN** a caller supplies resource_cf and a valid Configuration.Children.json for a root without readable XML
- **THEN** preparation can verify the existing provider's predefined values without a full configuration download and pack the registered new plan
