## ADDED Requirements

### Requirement: Verify CFE resource references against the original name bindings
When projection changes the names visible to the compiler, preparation SHALL still verify implicit UUID substitutions in supported unchanged resources against their original source and final target. It SHALL expose changed native records with unchanged whole files in the local review.

#### Scenario: Another form takes a name referenced by a role
- **WHEN** a new or surviving form takes another form's original name and the complete rights XML still references that name
- **THEN** preparation proves the substitution of the original UUID by the final UUID, rejects unrelated native changes, and identifies the changed rights stream in the file review

#### Scenario: The author also changes a resource
- **WHEN** a whole resource is edited during a rename
- **THEN** preparation keeps the explicit file diff and ordinary native checks instead of treating the complete edit as an implicit substitution

#### Scenario: The same stream moves without changing
- **WHEN** the verified native record is unchanged under a new path
- **THEN** the review reports the move without inventing a native content change
