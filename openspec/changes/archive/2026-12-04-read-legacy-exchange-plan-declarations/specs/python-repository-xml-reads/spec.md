## ADDED Requirements

### Requirement: Read verified legacy exchange plan declarations

CRS SHALL preserve revision-33 exchange plan declarations and verified revision-1 direct attributes when ibcmd-rs can export their complete projected declaration.

#### Scenario: An exchange plan uses the witnessed old record layouts

- **WHEN** ibcmd-rs omits the original declaration and accepts its temporary projection
- **THEN** CRS returns the whole XML after verifying the original identities and implicit defaults and retains the original native version bindings.
