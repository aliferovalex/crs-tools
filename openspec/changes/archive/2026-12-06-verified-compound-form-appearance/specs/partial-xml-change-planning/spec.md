## ADDED Requirements

### Requirement: Prepare verified compound form conditional appearance

CRS SHALL preserve conditional appearance with multiple comparisons and verified logical groups. It SHALL reconcile the unique left-field paths with the original native binding chains and accept supported value changes that retain the filter structure and operand types. It SHALL apply the same proof during CF and CFE preparation.

#### Scenario: An existing nested filter compares more than one field

- **WHEN** a whole form XML changes allowed typed values in a verified filter with nested groups and existing native bindings
- **THEN** the packet preserves the complete group tree, unchanged comparisons and original binding chains and contains only the requested value changes in the rule settings
