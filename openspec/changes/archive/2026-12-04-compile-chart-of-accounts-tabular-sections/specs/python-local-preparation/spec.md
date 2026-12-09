## ADDED Requirements

### Requirement: Prepare chart-of-accounts tabular declarations from XML

When stock compilation omits the submitted chart-of-accounts tabular collection, CRS SHALL compile the complete submitted sections and columns and validate their ordered identities against the original declaration. The result SHALL keep the native collection identity of the chart of accounts and SHALL pass the existing whole-declaration inverse checks before producing a packet.

#### Scenario: Compile edited or new tabular sections

- **WHEN** a caller supplies a chart-of-accounts declaration with added or edited tabular sections
- **THEN** preparation can use the submitted declaration and verified metadata context without a separately compiled CF
- **AND** the packet contains the sections, columns, and generated identities of the submitted declaration

#### Scenario: Verify column type identity

- **WHEN** a submitted column refers to a generated metadata type
- **THEN** any temporary compiler declaration SHALL preserve the intended type UUID in the real chart
- **AND** a missing or ambiguous type binding SHALL prevent acceptance of the packet
