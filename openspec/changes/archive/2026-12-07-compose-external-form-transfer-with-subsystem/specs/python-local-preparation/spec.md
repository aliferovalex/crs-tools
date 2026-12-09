## ADDED Requirements

### Requirement: Resolve subsystem content during external form transfer

CRS SHALL prepare the transfer of a managed form between existing external cubes together with a newly declared subsystem referencing the form at its final qualified path from complete or partial XML. It SHALL preserve the submitted path outside the temporary compiler input and verify the referenced UUID at its native Content position.

#### Scenario: Transfer an assigned cube form and reference it from a new subsystem

- **WHEN** a managed form is removed from one external cube and created under another with a new UUID, the default assignments are updated, and a new subsystem refers to the new form
- **THEN** the packet removes the first form, creates the new form, updates the owner collections and assignments, and binds the subsystem reference to the new form UUID
- **AND** the final export retains the subsystem's qualified form path and unrelated records are preserved
