# module-map Specification

## Purpose

Keep the architecture map in sync with the source tree so contributors can trace CLI and MCP operations to the modules that read repositories, transform data and publish local snapshots.

## Requirements

### Requirement: Discover project modules in the architecture map

The generator SHALL include Python modules discovered in the project source tree alongside the CLI and MCP launchers. It SHALL refuse an undocumented module or ambiguous short name before overwriting either representation.

#### Scenario: An adapter is added

- **WHEN** a new Python adapter has a unique name and a description
- **THEN** the map includes it and its statically identifiable calls without a separate adapter list

#### Scenario: A module is missing a description or has a duplicate name

- **WHEN** a module has no description or shares a Python module key with another file
- **THEN** generation fails and identifies the module

#### Scenario: The workspace sync flow is inspected

- **WHEN** the current map is generated
- **THEN** the map identifies component planning, CF and CFE export, snapshot publication and the boundary between local Git writes and read-only 1C access
