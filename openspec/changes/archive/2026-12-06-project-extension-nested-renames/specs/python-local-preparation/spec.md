## ADDED Requirements

### Requirement: Prepare verified renames of own stored CFE children

CRS SHALL prepare the rename of a supported own stored child whose whole CFE export retains its UUID, class and parent identity. The packet SHALL update the child's descriptor name and retain original source preconditions.

#### Scenario: An existing nested subsystem is renamed

- **WHEN** a whole tree renames a nested own subsystem and retains the owner's registration and descendant UUIDs
- **THEN** the packet changes the renamed subsystem's body and descriptor
- **AND** the parent's registration and descendants retain their original native versions

#### Scenario: An existing nested template is renamed and its resource is edited

- **WHEN** the template retains its UUID and owner and the target edits its resource at the renamed path
- **THEN** the packet carries the verified resource update under the original stored template UUID

#### Scenario: An ancestor and a nested declaration are renamed together

- **WHEN** the whole target renames a verified ancestor and a stored child while keeping their identities and registration chain
- **THEN** a single packet carries the renamed descriptors and changed bodies
- **AND** the projected export accounts for the paths and references of unchanged records
