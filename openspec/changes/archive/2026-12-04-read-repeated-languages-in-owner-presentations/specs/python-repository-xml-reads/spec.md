## ADDED Requirements

### Requirement: Read repeated languages in verified owner presentations

CRS SHALL recover a whole Document or Catalog declaration when an otherwise exportable presentation with repeated language entries is omitted by the compiler's native reader.

#### Scenario: An owner presentation has two entries for the same language

- **WHEN** the native declaration matches a verified layout and the compiler exports its temporary projection
- **THEN** CRS returns the whole XML with every title and description entry in storage order, preserving the original native version binding.
