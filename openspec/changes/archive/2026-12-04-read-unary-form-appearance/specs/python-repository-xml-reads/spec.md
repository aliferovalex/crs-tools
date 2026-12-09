## ADDED Requirements

### Requirement: Read witnessed unary Filled conditional appearance from the original form

CRS SHALL preserve a witnessed unary Filled rule in the whole managed form XML.

#### Scenario: The stock exporter rejects the Filled rule

- **WHEN** a managed form contains a native conditional appearance stream with verified unary Filled rules and bindings
- **THEN** CRS exports the whole verified form including the original rules and binds it to the original native stream version

#### Scenario: An addressed XML edit uses existing native bindings

- **WHEN** the edit removes a witnessed rule or selects an existing form control with retained predicate, appearance parameters and verified native field bindings
- **THEN** CRS prepares the updated native settings and verifies the entire target Form.xml before packing the change

#### Scenario: An independently compiled form changes a Filled rule

- **WHEN** the supplied native form stream has the verified owner identity and its recovered complete XML matches the requested whole XML
- **THEN** package preparation may use that stream through the existing verified form_cf path

#### Scenario: A rule or its bindings cannot be verified

- **WHEN** the native settings, the bindings, the XML ownership or the remaining layout fail verification
- **THEN** CRS does not publish that form as complete XML
