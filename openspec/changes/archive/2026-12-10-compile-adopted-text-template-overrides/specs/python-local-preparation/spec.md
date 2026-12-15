## ADDED Requirements

### Requirement: Compile retained adopted text template overrides without a target CFE

For an extension whose edits affect retained adopted text template overrides, CRS SHALL compile each complete edited resource using ibcmd-rs and the verified source context. CRS SHALL verify the final CFE against the complete target XML and use the standard preparation route to check adoption bindings, registrations and packed stream versions.

#### Scenario: An override is added, edited or cleared

- **WHEN** the current CFE has a registered adopted common or nested text template and the target retains its identity, base binding and type
- **THEN** CRS SHALL emit just the resource stream change and the required property state transition
- **AND** an edit to existing override contents SHALL retain the complete native declaration

#### Scenario: The target contradicts the native adoption or resource state

- **WHEN** the verified binding, type, resource state or complete reverse export differs from the requested edits
- **THEN** preparation SHALL refuse to emit a packet
