## ADDED Requirements

### Requirement: Compose adopted owner assignment and local form registration changes

CRS SHALL compose verified reference assignments and stored child registrations
for a retained adopted owner using its native identity and the final declarations.

#### Scenario: An adopted business process gains a local form and overrides its task

- **WHEN** a whole CFE target registers a new local form and changes the verified task assignment of its retained adopted business process
- **THEN** the packet contains the owner body with both changes and the new form with its stream
- **AND** the task is a verified dependency with its original version and is outside the capture set.

#### Scenario: The target restores inheritance while removing the local form

- **WHEN** the whole CFE target removes the local form and restores the inherited task assignment
- **THEN** the packet removes the form and the local assignment edge while retaining the owner's identity and unchanged streams.
