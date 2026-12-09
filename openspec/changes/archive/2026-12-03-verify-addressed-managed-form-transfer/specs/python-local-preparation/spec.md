## ADDED Requirements

### Requirement: Prepare managed form transfer as creation and deletion

Addressed preparation SHALL accept a new managed form under a different
owner in the same submission that removes the old form, with both owner
declarations, the replacement's whole files and any required reference edits.

#### Scenario: Compile the replacement and its reference edits together

- **WHEN** the current owner removes a form and another owner registers a new UUID with the submitted whole form files
- **AND** submitted surviving references name the new form in its new owner
- **THEN** a single local packet removes the old UUID and creates the new form under the new owner
- **AND** its verified native references target the new UUID

#### Scenario: Reverse export shortens a subsystem form selector

- **WHEN** a whole subsystem declaration contains a qualified form reference
  and ibcmd-rs emits a shortened form name during the addressed reverse export
- **THEN** CRS can restore the qualified name from the UUID at the native
  Content position and the verified chain of native owner registrations
- **AND** CRS compares the whole restored XML with the submitted file

#### Scenario: Preserve the deletion guard

- **WHEN** a surviving object still refers to the deleted form
- **THEN** preparation refuses to publish the packet
