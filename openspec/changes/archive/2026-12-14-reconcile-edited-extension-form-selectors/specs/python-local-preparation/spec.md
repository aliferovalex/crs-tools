## ADDED Requirements

### Requirement: Reconcile explicit edits to owned managed form selectors in CFE

Local preparation SHALL accept additions, removals and redirections of verified external command selectors in an existing owned extension form and reconcile dependencies by stored owner. It SHALL retain independent links and refuse unexplained reference changes.

#### Scenario: New form with external commands

- **WHEN** a new owned form references commands verified in the target layout and declarations
- **THEN** its packet SHALL link to the stored owners, using the stronger dependency if another use requires it
- **AND** unverified feature identities SHALL still fail the creation check

#### Scenario: Explicit selector change

- **WHEN** an edited layout compiles and both layouts prove their selectors by XML name, native field, action and declaration
- **THEN** the packet contains the edited form stream and references its current command owners
- **AND** unchanged dependencies are excluded from write and capture

#### Scenario: Multiple uses of an owner

- **WHEN** an edit removes one use but another command or independent strong link still needs the owner
- **THEN** the form retains that dependency with the required strength

#### Scenario: Unproven selector

- **WHEN** a changed reference lacks native evidence or its old stored dependency is missing
- **THEN** the preparation fails before capture
