## ADDED Requirements

### Requirement: Complete preparation supports verified indexed loading with dynamic list settings storage

Complete preparation SHALL support indexed loading when the Configuration root assignment can be verified and the other requested changes are accepted by the stock loader.

#### Scenario: Only the verified assignment changes

- **WHEN** the masked XML is unchanged and the native assignment differs
- **THEN** preparation publishes the changed native root without a full bootstrap

#### Scenario: An independent indexed edit retains the assignment

- **WHEN** the stock indexed loader compiles other edited metadata with the root masked
- **THEN** the original assignment, root body and root native version survive unchanged

#### Scenario: Stock compilation rejects the staged edit

- **WHEN** the compiler rejects another part of the indexed preparation
- **THEN** the existing verified fallback remains available
