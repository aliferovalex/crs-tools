## ADDED Requirements

### Requirement: Prepare verified DataProcessor comments with other owner properties

CRS SHALL prepare a DataProcessor comment edit through the verified owner property route when the whole XML differs only in the comment and the common metadata structure, owner UUID and name match the source and compiled bodies. CRS SHALL verify the complete reverse export and preserve the original bytes outside the comment, existing relations and stream versions.

#### Scenario: An old exchange plan and a data processor are edited together

- **WHEN** a partial XML workspace changes the comments of an existing revision-33 exchange plan and an existing data processor with a verified comment slot
- **THEN** the shared owner-property route compiles both edits and emits both edited native bodies in one package
- **AND** unchanged dependencies and streams retain their contents and versions

#### Scenario: The data processor also changes an unrelated property

- **WHEN** its complete XML has a change outside the comment
- **THEN** the verified comment-only route does not accept that edit as a comment-only change
