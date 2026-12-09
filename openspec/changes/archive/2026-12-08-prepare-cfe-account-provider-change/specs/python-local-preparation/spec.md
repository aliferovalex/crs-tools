## ADDED Requirements

### Requirement: Reassign a registered subkonto provider in CFE

CRS SHALL prepare reassignment of a verified own chart of accounts to another
retained registered characteristic types chart, preserving the account chart
and predefined account identities when their requested UUIDs are unchanged.

#### Scenario: An existing account chart uses another registered provider

- **WHEN** the requested declaration and predefined values refer to the new provider
- **THEN** the packet graph reflects the assignment and the compiled subkonto use that provider
- **AND** unchanged providers remain outside the packet and capture plan

#### Scenario: The limit and provider change with equivalent predefined XML

- **WHEN** a provider reassignment also crosses zero and the account XML is semantically unchanged
- **THEN** CRS verifies both assignments and the change between native Undefined and empty subkonto tables
