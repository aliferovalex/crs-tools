## ADDED Requirements

### Requirement: Preserve the Configuration record for pure registration naming edits

Partial preparation SHALL preserve the original root record and native version when the whole submitted Configuration.xml differs only in the registered names of existing top-level objects, the compiler confirms their UUID memberships and order, and the root's external topology is unchanged.

#### Scenario: An existing document is renamed with its original UUID

- **WHEN** Configuration.xml changes only the registered name of the document and its native root collection still has the same members and order
- **THEN** the packet omits the Configuration record
- **AND** reverse export checks the submitted Configuration.xml and canonical document path

#### Scenario: A root property or collection also changes

- **WHEN** Configuration.xml changes an unrelated root property or the native root memberships or order
- **THEN** CRS applies the ordinary verified root update
