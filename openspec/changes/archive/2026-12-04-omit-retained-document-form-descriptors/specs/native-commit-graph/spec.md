## ADDED Requirements

### Requirement: Omit unchanged document form records on platform 8.5.1.1529

On platform 8.5.1.1529, CRS SHALL omit the managed-form record from the request and from the binary payload when a directly owning document is renamed with its original UUID and the sole verified change to the form is its derived repository path. The form SHALL remain registered under its document in the packet graph and its new file paths SHALL remain in the local working baseline. Other platforms and form changes SHALL retain the existing selection behavior.

#### Scenario: An existing document is renamed without a form edit

- **WHEN** the compiled form has its original identity, declaration, bindings, position and streams and the server-derived descriptor follows the new name of its existing document
- **THEN** the packet omits the form from its requests and changes
- **AND** the graph preserves the form's identity and its registration under the changed document

#### Scenario: The form is edited in the same placement

- **WHEN** the renamed document has a form with a real change to its declaration or streams
- **THEN** the packet includes the edited form and all required changed streams
