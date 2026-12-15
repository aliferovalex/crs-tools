## ADDED Requirements

### Requirement: Preserve omitted registered branches under a renamed owner

Sparse CF and addressed preparation SHALL use native registration evidence to carry unchanged stored branches across a rename of their existing owner when neither the old nor the new branch was submitted. The same evidence SHALL be checked during preparation replay. Omission alone SHALL NOT authorize removal or replacement.

#### Scenario: An existing owner is renamed without submitting its registered forms
- **WHEN** the owner retains its UUID and the native collection, parent, class and child identities prove the unchanged registrations
- **THEN** preparation preserves the original child bodies and streams, accounts for inherited descriptor paths and does not require separate child XML
- **AND** preparation follows the same packet inclusion and verification rules as a submission with unchanged children

#### Scenario: A branch contains explicit input or lacks native proof
- **WHEN** an input targets a child declaration or resource, or registration evidence is absent or conflicting
- **THEN** preparation does not silently carry the branch as unchanged and requires the applicable explicit input and ownership checks
