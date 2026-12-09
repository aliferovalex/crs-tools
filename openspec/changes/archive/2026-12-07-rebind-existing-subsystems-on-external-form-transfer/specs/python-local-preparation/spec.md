## MODIFIED Requirements

### Requirement: Resolve subsystem content during external form transfer

CRS SHALL prepare the transfer of a managed form between existing external cubes together with a newly declared or explicitly edited subsystem referencing the form at its final qualified path from complete or partial XML. It SHALL preserve the submitted path outside the temporary compiler input and verify the referenced UUID at its native Content position.

#### Scenario: Transfer an assigned cube form and reference it from a new subsystem

- **WHEN** a managed form is removed from one external cube and created under another with a new UUID, the default assignments are updated, and a new subsystem refers to the new form
- **THEN** the packet removes the first form, creates the new form, updates the owner collections and assignments, and binds the subsystem reference to the new form UUID
- **AND** the final export retains the subsystem's qualified form path and unrelated records are preserved

#### Scenario: Rebind an existing subsystem after transfer

- **WHEN** the submitted XML of an existing subsystem changes its Content reference from the old form to the form at its new owner
- **THEN** the packet keeps the subsystem UUID and existing child registrations, binds Content to the new form UUID at the submitted position, and preserves the other entries in their order
- **AND** the retired form UUID is absent from the subsystem relations
