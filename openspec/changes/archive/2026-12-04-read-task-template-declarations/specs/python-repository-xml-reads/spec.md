## ADDED Requirements

### Requirement: Read Task declarations with stored templates

When ibcmd-rs cannot read a Task because its verified stored Template collection is nonempty, CRS SHALL recover the Task XML with the registered template names in native order. CRS SHALL bind those names to native child UUIDs and preserve all original source versions.

#### Scenario: An indexed configuration contains a Task with templates

- **WHEN** the template UUIDs have verified child declarations at their native owner's canonical paths
- **THEN** the Task XML contains those names in collection order
- **AND** the original template files and native version bindings are preserved

#### Scenario: An addressed Task declaration is requested

- **WHEN** verified repository descriptions identify the registered template children
- **THEN** CRS returns the whole Task declaration with the registered template names
- **AND** the declaration does not require the contents of the template streams

#### Scenario: A template binding cannot be verified

- **WHEN** the child's UUID, class, owner or canonical path does not match the evidence
- **THEN** CRS SHALL report the complete declaration as unavailable
