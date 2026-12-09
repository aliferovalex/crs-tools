## ADDED Requirements

### Requirement: Prepare predefined data of an own chart of accounts

CRS SHALL prepare the complete `Ext/Predefined.xml` of an own chart of accounts
in a CFE with the stock CF encoder when the CFE compiler omits the change.
It SHALL reuse the verified declaration and predefined data of the subkonto
provider when required and validate the reverse export of the CFE.

#### Scenario: An account uses a retained predefined subkonto value

- **WHEN** the resource introduces or updates an account with a named subkonto from the linked chart
- **THEN** the packet contains the account resource and the reverse export retains the account UUID, the named value and the turnover setting
- **AND** an unchanged provider contributes compilation context and has no packet record

#### Scenario: Account predefined data is removed

- **WHEN** a complete export removes the resource and retained references permit removal
- **THEN** CRS removes the stream and verifies the absence of the XML file in the reverse export

#### Scenario: An own chart of accounts is created with predefined data

- **WHEN** a complete export registers a new chart with its `Predefined.xml` and a resolvable subkonto provider
- **THEN** the packet contains the new chart, its verified stream and its root registration
