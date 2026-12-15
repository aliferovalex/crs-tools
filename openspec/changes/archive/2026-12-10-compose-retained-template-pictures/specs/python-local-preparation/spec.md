## ADDED Requirements

### Requirement: Compose retained graphical template picture references with other CFE edits

An existing verified common picture reference in an adopted graphical template SHALL NOT prevent complete CFE XML preparation of other changes. CRS SHALL preserve the original packed template stream whenever its native content is unchanged.

#### Scenario: An unrelated module changes

- **WHEN** a module is edited and a retained adopted graphical template references a common picture
- **THEN** the packet contains the module change without a new template stream version

#### Scenario: A common picture is replaced under the same name

- **WHEN** a retained graphical template references a picture replaced by a registered picture with the same name and a new UUID
- **THEN** the template's readable XML remains equivalent while its native link and repository dependency point to the replacement
- **AND** preparation verifies the exact native substitutions and preserves the adoption binding
