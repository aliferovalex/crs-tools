## ADDED Requirements

### Requirement: Combine addressed root registrations and root resources

Addressed preparation SHALL accept a native root collection plan together
with supported whole root resource files or explicit versioned resource
removals and shall produce at most one local packet. It SHALL preserve root
bytes and streams outside the reviewed changes.

#### Scenario: Compile references to newly registered objects

- **WHEN** a caller supplies a collection addition and a root resource that
  references the newly registered metadata
- **THEN** CRS compiles and verifies the resource against the projected
  declarations and packages the new object and root body and stream changes
  together

#### Scenario: Remove an object and its references together

- **WHEN** a caller removes a registration and updates or removes the root
  resource that referenced the removed object
- **THEN** CRS checks the final streams and projected dependencies, and
  rejects any remaining dangling reference

#### Scenario: Reject conflicting or unverified bundles

- **WHEN** a supplied whole resource competes with an explicit removal,
  an original stream version changed or a whole target cannot be verified
- **THEN** no packet is published
