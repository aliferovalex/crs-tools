## ADDED Requirements

### Requirement: Prepare native root registration edits from addressed snapshots

Addressed preparation SHALL accept a `Configuration.Children.json` plan for the
selected configuration root even when its XML cannot be exported. It SHALL verify
each changed group's original UUID order against the native source snapshot and
coherent graph, compile required declarations, and update the proven groups
while preserving root bytes outside them.

#### Scenario: Read the current plan template

- **WHEN** a caller requests the current root collections over CLI or MCP
- **THEN** CRS returns the native UUID order, the current root UUID and its
  object version using a coherent graph and the root body only
- **AND** no compiler or full configuration archive is required

#### Scenario: Compile edited root collections

- **WHEN** a caller supplies a matching root collection plan and whole files
  for new objects
- **THEN** CRS can prepare creation, deletion or a position change using only
  addressed snapshots and the normal compiler and graph checks
- **AND** the review identifies the changed UUID lists and excludes the temporary
  root declaration

#### Scenario: Refuse unsafe registrations

- **WHEN** the plan is stale, a competing Configuration.xml is submitted, a required whole declaration is missing, a native
  reference would be left dangling, or the compiled member identity differs
- **THEN** no packet is published

#### Scenario: Prepare locally

- **WHEN** the caller prepares or rejects the plan
- **THEN** no capture or commit request is issued
