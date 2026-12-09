## ADDED Requirements

### Requirement: Validate Configuration default roles as typed native references

When the Configuration declares default roles, packet preparation SHALL
verify the native role list and its companion scalar against the Role
identities in each verified source or target declaration. Only proven
MDObjectRef wrappers in that list SHALL be excluded from generic UUID-count
comparison.

#### Scenario: Compile a change to default roles

- **WHEN** ibcmd-rs compiles a whole root declaration with an added, removed or replaced default role
- **THEN** preparation binds the resulting role UUIDs and retains the normal source and target graph checks
- **AND** the inverse export represents the requested list

#### Scenario: Reject invalid native bindings

- **WHEN** the default role list or companion scalar differs from the declared UUIDs
- **THEN** packet preparation fails
- **AND** an extra wrapper UUID outside the verified property remains subject to ordinary validation
