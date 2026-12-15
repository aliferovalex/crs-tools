## ADDED Requirements

### Requirement: Register and remove an adopted extension role

The complete CFE preparation route SHALL register an adopted role with a verified base role UUID, using the root collection lifecycle. CRS SHALL verify the native adoption binding, the declared extension state and any complete rights resource and its UUID selectors. CRS SHALL refuse an initial rights state that cannot be confirmed through reverse export. Removal SHALL obey the retained dependency checks used for other stored objects.

#### Scenario: Register an adopted role with explicit rights

- **WHEN** a verified target CFE adds an adopted role to the root and its complete rights export matches the requested files
- **THEN** the packet updates the root collection and adds the role body and rights stream with verified links

#### Scenario: Remove an adopted role

- **WHEN** the target CFE removes the role registration and resource and no retained object still references the role
- **THEN** the packet updates the root collection and removes the role
- **AND** a retained reference prevents preparation

#### Scenario: Register an adopted role without a rights stream

- **WHEN** Designer exports a verified adopted role declaration with no rights file and the target CFE contains no corresponding stream
- **THEN** the packet adds the role body and its registration with no rights stream

### Requirement: Add and remove an existing extension role rights stream

CRS SHALL correlate the presence of the whole rights file with the presence of its native stream and reconcile its dependency links even when the owner declaration is unchanged. For an adopted role, its native identity and binding SHALL remain stable and an omitted hidden right SHALL block preparation.

#### Scenario: Add or remove the complete rights resource of an existing adopted role

- **WHEN** the verified target adds or removes the whole rights resource and keeps the declared and native role identity and binding
- **THEN** the packet preserves the role body, changes the stream inventory and reconciles the resource links
