## ADDED Requirements

### Requirement: Embedded command selectors with native-only form context
Addressed and partial CF preparation SHALL allow an unchanged registered owner to supply a managed form command from a verified native command collection without an exported owner declaration.

#### Scenario: Two command features share an owner
- **WHEN** a managed button or panel targets an existing embedded command
- **THEN** preparation SHALL prove the command UUID and action in the corresponding form slot and the command feature on the registered owner
- **AND** the dependency SHALL reference the stored owner without writing that owner or its command modules

#### Scenario: Retargeting and removing commands
- **WHEN** a form switches between verified features of a stationary owner or removes its last selector
- **THEN** preparation SHALL reconcile the weak dependency by owner, preserving other confirmed uses
- **AND** missing or ambiguous command identities, stale owners and mismatched native feature evidence SHALL prevent the shortcut
