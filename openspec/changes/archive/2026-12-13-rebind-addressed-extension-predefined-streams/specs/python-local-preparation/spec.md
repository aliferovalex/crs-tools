## ADDED Requirements

### Requirement: Addressed predefined references between extension charts
For supported retained extension charts, addressed preparation SHALL detect a replacement of a named predefined value used by a retained chart and verify the resulting dependent stream using the same native identity rules as full extension preparation. It SHALL preserve unrelated content and links and report each inferred stream and its owner before capture.

#### Scenario: An account or calculation resource references a replaced value
- **WHEN** only the provider file is submitted and the native consumer refers to the old value under the verified provider
- **THEN** preparation includes both verified streams with their packed versions and preserves the submitted file diff

#### Scenario: An unrelated value is replaced
- **WHEN** a linked chart does not contain a matching provider and item pair
- **THEN** the linked chart is not added to the packet or capture plan

#### Scenario: A replacement cannot be proved
- **WHEN** a required stream, typed replacement or unchanged context cannot be verified
- **THEN** preparation fails without publishing a packet
