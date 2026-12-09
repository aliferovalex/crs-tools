## ADDED Requirements

### Requirement: Preserve verified flowchart addressing during complete CF preparation

Complete CF preparation SHALL project the new name of a retained value in
a bound flowchart using the native addressing reference pair. If the
projected name is the only XML change and the whole export verifies, the
original native stream SHALL be retained.

#### Scenario: An addressing value is renamed in a complete export

- **WHEN** a predefined value gets a new name with the same UUID and TypeId
- **THEN** preparation can retain the original flowchart stream and include the provider change in the package
