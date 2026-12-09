## ADDED Requirements

### Requirement: Preserve witnessed legacy form properties, events and rules

CRS SHALL preserve verified legacy form card, palette, drag, scale, event and conditional appearance data in a whole form export.

#### Scenario: The compiler omits a witnessed native property

- **WHEN** the original stream proves a card-button property, picture drag property or form scale variant
- **THEN** CRS restores that exact value at the matching owner and preserves whole-form verification

#### Scenario: The compiler cannot emit the witnessed palette name directly

- **WHEN** the original button contains the verified Purple palette tuple and the compiler decodes its temporary substitute
- **THEN** CRS restores Purple at that same button and retains the original stream binding

#### Scenario: The compiler writes a known root event as its UUID

- **WHEN** the root event UUID and its handler match the verified native event table
- **THEN** CRS emits the Designer event name and retains that handler

#### Scenario: A form has a boolean equality rule

- **WHEN** the native conditional appearance has a verified Equal predicate with a typed boolean and proven field binding
- **THEN** CRS preserves the predicate, target selection and presentation values in the exported XML
