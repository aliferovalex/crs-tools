## ADDED Requirements

### Requirement: Prepare initially adopted templates from complete CFE XML

CRS SHALL prepare the first registration of a supported adopted template from complete CFE XML with its declared template type and base binding. A local override SHALL be compiled as a complete resource with verified dependencies.

#### Scenario: An adopted graphical template is registered with a local override

- **WHEN** complete CFE XML adds the adopted template and its graphical resource with a reference to a registered common picture
- **THEN** the packet includes the template declaration, the whole verified stream and the updated owner collection
- **AND** the declaration retains its base binding and override state and the stream references the registered picture UUID

#### Scenario: A template is first adopted without a local override

- **WHEN** complete CFE XML registers an inherited template without a resource
- **THEN** the packet contains a verified adopted declaration with the inherited state and no local template stream
