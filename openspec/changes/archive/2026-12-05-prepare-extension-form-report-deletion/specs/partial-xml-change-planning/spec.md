## ADDED Requirements

### Requirement: Extension CFE preparation deletes verified root reports and common managed forms

Extension CFE preparation SHALL prepare deletion of a report or common managed form directly registered by the root when the complete target XML and compiled CFE remove its whole object and owned records. It SHALL reconcile every affected ordered root collection and reject incoming relations from retained objects. It SHALL verify that the common managed form stream covers the whole form and its module when present. This route SHALL require a separate approved commit to write to the repository.

#### Scenario: The caller deletes a report and a common managed form together

- **GIVEN** a verified CFE and full target XML remove the report and form declarations, their files and the two root registrations
- **WHEN** preparation verifies the compiled CFE and builds the local packet
- **THEN** it updates the root collections and removes both object identities and the form stream
- **AND** it preserves unrelated objects and their streams
