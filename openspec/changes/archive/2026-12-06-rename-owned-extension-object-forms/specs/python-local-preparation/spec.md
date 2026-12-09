## ADDED Requirements

### Requirement: Rename an own extension object form with its UUID

CRS SHALL prepare renaming an own managed form of a supported own extension object when its UUID and owner are stable. CRS SHALL verify the complete target XML, including the owner's registration and assignments, and preserve native bindings whose UUIDs are unchanged.

#### Scenario: An extension object's default form changes its name

- **WHEN** the target renames the form and updates its registration and default-form XML references to the new name
- **THEN** the packet changes the name of the existing form under the same owner
- **AND** unchanged owner and form stream records retain their contents and versions

#### Scenario: An extension object's renamed form also has an edited layout

- **WHEN** a supported form rename also changes the layout
- **THEN** the changed form stream belongs to the existing UUID and the same owner
- **AND** unchanged owner assignments retain their target UUIDs
