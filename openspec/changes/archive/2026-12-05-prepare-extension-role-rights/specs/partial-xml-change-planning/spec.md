## ADDED Requirements

### Requirement: Extension CFE preparation packages own role rights

For own extension roles whose whole files compile and export faithfully, preparation SHALL support role creation, removal and rights changes. It SHALL bind the Rights.xml file to the native rights stream and resolve its native object and field references to verified owners. It SHALL preserve the unchanged role declaration and unrelated graph dependencies.

#### Scenario: An existing role loses a configured permission

- **GIVEN** a bound extension CFE contains an own role with rights referencing an existing extension object
- **WHEN** a whole Rights.xml edit removes those rights and the compiler proves the target
- **THEN** the packet contains the updated rights stream and retains the original role body
- **AND** the dependency on that object is removed from the rights graph while unrelated dependencies remain

#### Scenario: An existing role changes a field restriction

- **GIVEN** an own extension role restricts a standard catalog attribute
- **WHEN** the edited Rights.xml changes only the condition and compiles faithfully
- **THEN** the packet preserves the object binding and changes the restriction in the rights stream

#### Scenario: An extension creates or removes an own role

- **GIVEN** a target adds or removes a complete role, its rights file and its root registration
- **WHEN** CRS prepares the compiled change
- **THEN** the packet reflects the exact role registration and native records being added or removed
- **AND** any retained incoming reference prevents removal
