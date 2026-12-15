## ADDED Requirements

### Requirement: Prepare verified local changes to an adopted managed form

CRS SHALL verify the managed form's extension and base identities and its owner registration. It SHALL reconcile local reference changes against the corresponding native form and complete XML while preserving the verified inherited layout during local edits.

#### Scenario: An adopted form adds a typed local attribute

- **WHEN** the compiled form adds an attribute with a verified extension metadata type and retains its adopted binding and inherited layout
- **THEN** the packet records the changed form stream and its local reference while retaining the other relations

#### Scenario: A local edit alters the inherited layout

- **WHEN** the form edit also changes its inherited layout or adoption binding
- **THEN** the local edit path refuses the packet

#### Scenario: An adopted form changes a root event interceptor

- **WHEN** the compiled form has a verified root event table with a changed interceptor and retains the inherited layout
- **THEN** the packet preserves the whole form stream and excludes the event selectors from the metadata graph

### Requirement: Register and remove an adopted managed form

CRS SHALL use the normal root or adopted owner collection to register a verified adopted form. The packet SHALL carry its whole local and inherited layout and include relations from the local interface. Removal SHALL verify that no retained object still references the form.

#### Scenario: An adopted common or nested form is added or removed

- **WHEN** the verified target adds or removes an adopted managed form of a supported owner
- **THEN** the package changes its owner registration and adds or removes the form with its stream
