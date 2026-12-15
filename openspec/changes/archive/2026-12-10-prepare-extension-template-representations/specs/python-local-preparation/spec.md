## ADDED Requirements

### Requirement: Prepare an extension template representation change

Complete CFE preparation SHALL accept a verified representation change for an existing own common or nested template when the exported declarations and whole resources match the source and target CFE. CRS SHALL verify both native type discriminators and account for files bound to either representation. The packet SHALL preserve the template UUID and registration, include the changed declaration and resource, and reconcile dependencies from both resources.

#### Scenario: An existing Data Composition Schema becomes a text template

- **WHEN** Designer accepts the target CFE with the same template identity and owner and exports the target declaration and complete text resource
- **THEN** the packet contains the new declaration and text resource while dropping links used only by the source schema
- **AND** the review identifies the obsolete schema file and the new text file

#### Scenario: A text template becomes a typed Data Composition Schema

- **WHEN** the verified target replaces the full text resource with a schema that references a metadata type
- **THEN** the graph includes the resolved owner of that type and keeps unrelated relations
