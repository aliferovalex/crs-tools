## ADDED Requirements

### Requirement: Recreate root members using verified native registrations

Historical recreation SHALL prepare registrations for top-level objects from
the current native root snapshot. It SHALL preserve the current root settings
and shall not require its current Configuration.xml.

#### Scenario: Recreate deleted root members

- **WHEN** a caller selects deleted top-level objects with complete historic
  files and supported native root collection slots
- **THEN** the local packet adds their UUIDs to the pinned current collections
- **AND** the review identifies the generated root registration plan with the
  historical source files
