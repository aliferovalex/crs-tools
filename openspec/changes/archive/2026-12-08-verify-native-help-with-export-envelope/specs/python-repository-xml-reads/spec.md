## ADDED Requirements

### Requirement: Verify native help pages across the compiler export envelope

CRS SHALL compare the exact native help inventory to the exported page
index and complete companion files. For an HTML page CRS SHALL use the
same file comparison as the preparation pipeline, including its recognized
UTF-8 BOM, fixed Designer DOCTYPE, and line ending normalization.
Attachments SHALL remain byte-for-byte identical.

#### Scenario: The compiler adds the known HTML export prefix

- **WHEN** a whole exported help page differs from the native page only by the recognized export prefix or line endings
- **THEN** CRS recognizes the complete page as verified

#### Scenario: The compiler changes page content or an attachment

- **WHEN** content, an unsupported DOCTYPE, a required page, or any attachment differs from the native help stream
- **THEN** CRS rejects the exact proof for that resource
