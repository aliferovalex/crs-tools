## ADDED Requirements

### Requirement: Normalize managed form XML within partial bootstrap

CRS SHALL apply the same semantically verified staging to a namespace-prefixed managed form when compiling a selected branch from a partial base. This transformation SHALL be limited to the compiler input and SHALL leave the working and frozen snapshots untouched.

#### Scenario: Create an owned managed form with a prefixed root

- **WHEN** the selected partial-XML branch creates a managed form whose root is named with the managed form namespace prefix and either `WindowOpeningMode` or `Group` is omitted
- **THEN** the temporary bootstrap input allows ibcmd-rs to recognise the same XML dialect as the unprefixed equivalent
- **AND** the prepared packet passes the usual resource and native graph checks before promotion
