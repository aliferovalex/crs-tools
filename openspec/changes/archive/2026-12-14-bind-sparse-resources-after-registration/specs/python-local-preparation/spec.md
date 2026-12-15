## ADDED Requirements

### Requirement: Plan resources from verified relocated CF child registrations

Sparse CF preparation SHALL use a verified inherited child declaration in resource planning when the renamed parent still registers the same native UUID, class, owner and child name. It SHALL retain unrelated resource streams and validate the submitted edit through the ordinary compiler and review checks.

#### Scenario: An existing attachment belongs to the form of a renamed catalog
- **WHEN** only the attachment is edited under the new registered form path and the child declaration and layout are absent
- **THEN** the packet includes the edited stream and the same changed and requested objects as complete input
- **AND** the layout retains its contents and version after local promotion

#### Scenario: A path or identity is in conflict
- **WHEN** the child has no matching registration or there is a competing edit at its old path
- **THEN** preparation refuses to infer resource ownership from the destination path alone
