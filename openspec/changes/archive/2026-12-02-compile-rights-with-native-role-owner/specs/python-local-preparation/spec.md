## ADDED Requirements

### Requirement: Compile existing Rights.xml when the role has no XML declaration

CRS SHALL compile the whole existing Rights.xml of a native-only role using its verified canonical owner path. It SHALL retain the original role body and bind the compiled rights to its repository dependency graph.

#### Scenario: An unchanged Rights.xml refers to a replaced field

- **WHEN** a field is replaced under its current name while a native-only role's saved rights refer to that field
- **THEN** the packet contains the new field UUID in the rights stream and retains the original role body
- **AND** matching rule names and rule states survive reverse export

#### Scenario: An unchanged access restriction uses a replaced field

- **WHEN** a field is replaced under its current name and appears only as a typed field in the role's restriction
- **THEN** the packet updates the field UUID in the restriction and preserves the condition in the whole Rights.xml

#### Scenario: Only the whole Rights.xml is edited

- **WHEN** the working directory contains an edited whole existing Rights.xml for a native-only role
- **THEN** the packet applies the edited rights with the same role body and does not require the role's XML declaration
