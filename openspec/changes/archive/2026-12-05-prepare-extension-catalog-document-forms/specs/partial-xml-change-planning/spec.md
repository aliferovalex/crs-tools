## ADDED Requirements

### Requirement: Extension CFE preparation reconciles own catalogs and documents and their managed forms

Extension CFE preparation SHALL prepare creation and deletion of own root catalogs and documents with verified managed forms and standalone modules. It SHALL reconcile their managed form collections and verified default object form assignments. It SHALL reject unexplained native changes and retained references to deleted identities.

#### Scenario: An extension creates a catalog and a document with default object forms

- **GIVEN** complete target XML registers both owners and their managed forms with default object form assignments
- **WHEN** ibcmd-rs compiles and verifies the CFE
- **THEN** the packet graph contains the root registrations, the owners and the complete form records
- **AND** the default object form assignments come from the verified native owners

#### Scenario: An extension removes one default form and adds another under an existing owner

- **GIVEN** a catalog and a document already exist in the source CFE
- **WHEN** the target removes the catalog's default form and registers a new default form under the document
- **THEN** the packet removes the old form and adds the new form with its own UUID
- **AND** both owner assignments are verified while the root and their standalone modules keep their native records

#### Scenario: An extension deletes both owner branches

- **GIVEN** the source CFE contains both owners, their managed forms and modules
- **WHEN** the target removes both root registrations and their complete subtrees with no retained incoming references
- **THEN** the packet removes both owners, forms and associated streams
