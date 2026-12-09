## ADDED Requirements

### Requirement: Validate platform support for index resources in CFE

On platform series through 8.5.4, full extension preparation SHALL reject a nonempty additional-index resource for a registered owner and a nonempty aggregates resource for an own accumulation register. It SHALL identify the owner and resource before invoking the compiler, including when a native donor is supplied.

#### Scenario: An extension target adds unsupported resources

- **WHEN** a registered object supplies additional indexes or an own accumulation register supplies aggregates
- **THEN** preparation reports the platform restriction before compiling the target

#### Scenario: An extension enables ordinary field indexing

- **WHEN** a supported field changes its ordinary indexing property with no additional-index definitions
- **THEN** the resource check allows ordinary preparation and verification

#### Scenario: An extension supplies an empty resource representation

- **WHEN** the resource contains no definitions in an explicitly empty representation
- **THEN** the platform boundary check allows the ordinary resource checks to continue
