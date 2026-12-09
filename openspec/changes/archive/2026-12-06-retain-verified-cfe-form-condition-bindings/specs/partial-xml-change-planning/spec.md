## ADDED Requirements

### Requirement: Preserve verified conditional appearance bindings in CFE preparation

CRS SHALL apply the verified whole form conditional appearance editor to eligible existing CFE form streams and preserve their native bindings. It SHALL verify the complete resulting XML and use the exact edited streams in the prepared package.

#### Scenario: An existing rule changes a boolean value together with another object

- **WHEN** a CFE changes the operand of an existing verified `Equal` rule and changes a separate module
- **THEN** the resulting CFE and local package contain both changes, the verified form binding is retained, and unrelated native records remain unchanged
