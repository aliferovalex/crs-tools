## ADDED Requirements

### Requirement: Read nonempty predefined accounts without subkonto

CRS SHALL recover the whole Predefined.xml for a verified chart with a zero subkonto limit. Any temporary characteristic types owner and empty table SHALL remain inside the compiler input. The public resource SHALL retain the expected original owner, account UUIDs and hierarchy.

#### Scenario: Read a chart with no named subkonto owner

- **WHEN** a caller reads a chart with a zero subkonto limit and existing predefined accounts
- **THEN** the complete file is available with the same account UUIDs, properties and nested items as the platform XML
- **AND** source CF bytes and other exported files are preserved
