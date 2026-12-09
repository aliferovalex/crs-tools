## ADDED Requirements

### Requirement: Reconcile verified calculation resource dependencies in CFE

CRS SHALL derive dependencies of an existing own calculation chart from its
verified declaration and predefined calculation stream, including when only
the stream changes. It SHALL preserve a dependency while either source still
refers to it.

#### Scenario: A leading calculation type points to a different plan

- **WHEN** a whole predefined calculation resource introduces a verified cross-plan link and leaves its declaration unchanged
- **THEN** the commit graph includes the provider and the package only changes the resource of its owner
- **AND** the unchanged provider is outside the capture list

#### Scenario: The last reference to the provider is removed

- **WHEN** the edited declaration and predefined resource no longer reference a provider
- **THEN** the final graph removes that dependency while preserving the other relations

#### Scenario: An existing plan gains or loses its complete resource

- **WHEN** a whole predefined calculation resource with a cross-plan link is added or removed
- **THEN** the graph reflects that link whenever it is present in the declaration or in the resulting resource
