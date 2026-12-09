## ADDED Requirements

### Requirement: Compile existing ExchangePlan Content.xml without the owner's declaration

CRS SHALL compile the whole existing Content.xml of a native-only exchange plan when its canonical owner and resource are verified against the partial basis and native graph. It SHALL preserve the exchange plan body and unrelated streams.

#### Scenario: An object in frozen exchange content is replaced

- **WHEN** a referenced object is replaced under its current name and the native-only exchange plan's Content.xml is available only in the stored basis
- **THEN** the packet uses the new UUID in the exchange content stream and reconciles the plan's dependency graph
- **AND** the same readable selector and AutoRecord value survive reverse export

#### Scenario: Only the whole Content.xml changes

- **WHEN** the current working tree contains an edited whole existing Content.xml for a native-only exchange plan
- **THEN** local compilation and preparation change the reviewed stream while retaining the original owner body
