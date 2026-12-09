## ADDED Requirements

### Requirement: Prepare explicit default role assignments from a native root plan

The CLI and MCP root collections query SHALL include the current ordered default role UUIDs when supported by the native root layout. Configuration.Children.json SHALL accept an optional `default_roles` edit with before and after UUID lists. Addressed and partial preparation SHALL validate those lists against the source assignment and final root role registrations.

#### Scenario: Explicitly change the assignment list without root XML

- **WHEN** a caller changes the default role list in Configuration.Children.json
- **THEN** preparation uses ibcmd-rs to encode the exact ordered list and companion scalar
- **AND** the review shows the before and after identities and preserves unrelated root fields and existing role bodies
- **AND** an empty after list clears the assignments

#### Scenario: Change role registrations and assignments together

- **WHEN** the same plan registers a role from a whole declaration or removes a role
- **THEN** the assignment list can include a verified new role UUID and exclude removed roles
- **AND** nonexistent, non-role, removed, and duplicate UUIDs are rejected

#### Scenario: Reapply a plan or submit an old before list

- **WHEN** the observed assignment equals the intended after list
- **THEN** the assignment is already applied and introduces no change
- **AND** an observed assignment that differs from both lists is rejected
