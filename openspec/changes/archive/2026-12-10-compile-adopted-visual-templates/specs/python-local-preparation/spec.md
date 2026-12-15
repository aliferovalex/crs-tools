## ADDED Requirements

### Requirement: Compile retained adopted visual templates with verified dependencies

CRS SHALL prepare whole overrides of retained adopted graphical schemas and data-composition appearance templates using the verified metadata declarations of the corresponding source or target revision. It SHALL preserve the native adoption and reconcile dependencies and stream versions in the ordinary package.

#### Scenario: An override changes a graphic attachment or an appearance property

- **WHEN** a whole retained adopted graphic or appearance resource is modified
- **THEN** CRS SHALL verify the complete target resource, including declared attachments
- **AND** unchanged adoption metadata and other packed records SHALL be preserved

#### Scenario: A visual provider is added or removed in the same package

- **WHEN** an edited visual template adds or releases a reference to a provider that is added or removed in the same target
- **THEN** compilation SHALL use the declarations registered in the target
- **AND** the assembled packet SHALL reflect the verified native dependencies
