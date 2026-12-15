## ADDED Requirements

### Requirement: Resolve registered providers for addressed template changes

CRS SHALL resolve the classified references of a submitted template against the registered metadata declarations of the pinned extension revision. It SHALL preserve class and owner identity and reconcile the native packet relations using those verified declarations.

#### Scenario: An addressed template references an existing provider

- **WHEN** the submitted whole resource refers to a provider already registered in the same extension and absent from the source resource context
- **THEN** CRS SHALL obtain its verified declaration by class and registration
- **AND** the assembled packet SHALL contain the verified new native relation

#### Scenario: A target uses an optional style name

- **WHEN** the submitted resource uses a style name that may refer to a built-in value or a stored StyleItem
- **THEN** CRS SHALL resolve stored StyleItems by the pinned style registry
- **AND** an unresolved name SHALL only be treated as built-in after checking that registry
