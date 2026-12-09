## ADDED Requirements

### Requirement: Verify the native boundaries of a presentation-only workspace edit

CRS SHALL rederive a presentation-only plan from the authenticated frozen and submitted whole XML and verify the exact native slot replacement when binding the partial compilation artifact.

#### Scenario: A presentation-only compilation is bound to the current source

- **WHEN** the compiled CF is reviewed for packaging
- **THEN** CRS checks the original object versions and bodies, proves that only the requested presentation fields changed, and retains existing metadata relations.

#### Scenario: An object is registered under a retained parent

- **WHEN** a presentation-only update needs to confirm its parent registration
- **THEN** CRS checks the parent's original and local body version, metadata identity and native registration independently of the parent's unrelated external streams.
