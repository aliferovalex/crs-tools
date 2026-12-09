## ADDED Requirements

### Requirement: Extension preparation handles an own accounting or calculation branch

CRS SHALL prepare compiler-verified creation and removal of own charts of accounts, charts of characteristic types, accounting registers and calculation registers in the CFE stored-object lifecycle. It SHALL reconcile their features, root registrations and final dependencies with the repository archive.

#### Scenario: Creation of related charts and registers

- **WHEN** the complete target CFE introduces own charts or registers with links to new or retained objects
- **THEN** the packet includes their verified native records and root registrations and retains the target links

#### Scenario: Removal with an incoming reference

- **WHEN** the target removes a chart or register but a retained object still references an identity in that branch
- **THEN** preparation refuses to publish a usable packet
