## ADDED Requirements

### Requirement: Prepare changes to verified owner presentations with repeated languages

CRS SHALL preserve repeated languages in supported presentation fields when the compiler can build the submitted Document or Catalog declaration with its required context.

#### Scenario: A presentation entry is edited or preserved during another edit

- **WHEN** addressed or workspace preparation compiles a whole owner declaration with its required context
- **THEN** CRS verifies the compiled XML including every presentation entry and preserves the original version for preflight checks.
