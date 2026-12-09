## ADDED Requirements

### Requirement: Keep the native root review independent of selected resource roles

An addressed review SHALL show the selected root registration changes, with DefaultRoles present when the root edit changes them. Stream roles from other selected objects SHALL NOT appear as default role assignments or prevent the review from being generated.

#### Scenario: Combine a root collection edit and a module removal

- **WHEN** a caller prepares a verified root collection edit with an explicit module removal and no change of default role assignments
- **THEN** the CLI and MCP return the combined packet and review without a default role edit
