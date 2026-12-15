## ADDED Requirements

### Requirement: Addressed independent resources of retained extension owners
Local preparation SHALL accept a group of whole help resources with their attachments and independent standalone module edits on existing own objects of a verified extension without requiring the caller to submit unchanged declarations. It SHALL bind each resource to its registered owner on one repository snapshot and verify the resulting files using the extension compiler.

#### Scenario: Publish help and edit an independent module
- **WHEN** an existing own form gains help and an existing common module changes on the same extension revision
- **THEN** the packet contains only the changed owners and active streams, with versions derived from their packed bytes
- **AND** the retained form layout keeps its prior version without being sent and all owner bodies and registrations remain intact

#### Scenario: Ambiguous ownership or compiler side effects
- **WHEN** a selected owner is absent, a file lacks a unique binding, or compilation changes a record outside the proven stream set
- **THEN** preparation refuses to publish a packet

#### Scenario: No effective change
- **WHEN** all whole resource groups match their verified source
- **THEN** local preparation reports no changes and produces no packet
