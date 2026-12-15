## ADDED Requirements

### Requirement: Resolve reused inline names in retained extension selectors
CRS SHALL derive changed inline identities from the same typed name under a surviving extension owner and prove native reference substitutions before including an unchanged selector file in a plan.

#### Scenario: An inline command name acquires a different identity
- **WHEN** an unchanged own role or supported command interface refers to that name and the ordinary reverse export differs
- **THEN** CRS may use the target compiler stream only if the original references and all substituted native fields agree and the complete reverse export matches
- **AND** the plan independently identifies the changed native resource even though its XML is unchanged

#### Scenario: The target resource contains an unexplained difference
- **WHEN** the compiled resource retains the stale UUID or changes another field, or an explicit XML edit fails verification
- **THEN** CRS SHALL refuse recovery of the resource as an implicit reference substitution
