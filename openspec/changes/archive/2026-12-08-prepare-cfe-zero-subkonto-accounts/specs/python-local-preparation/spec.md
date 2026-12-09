## ADDED Requirements

### Requirement: Prepare CFE predefined accounts with a zero subkonto limit

CRS SHALL preserve the native Undefined subkonto cells and recover the full
predefined account XML for a verified own chart of accounts with a zero limit,
whether a characteristic types chart is configured or absent.

#### Scenario: An existing chart with no subkonto gains or changes predefined accounts

- **WHEN** a complete CFE export adds or changes the chart's predefined account data
- **THEN** the packet contains the verified resource and the reverse export matches the requested account data
- **AND** temporary projection declarations stay outside the final CFE and packet

#### Scenario: The zero-subkonto resource is removed or retained beside another edit

- **WHEN** the resource is removed or left untouched while another object changes
- **THEN** the packet removes the stream only in the removal case and preserves the exact packed stream in the retained case
