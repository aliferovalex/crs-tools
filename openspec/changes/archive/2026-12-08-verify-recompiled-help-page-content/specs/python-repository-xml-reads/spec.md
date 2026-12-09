## MODIFIED Requirements

### Requirement: Verify native help pages across the compiler export envelope

CRS SHALL verify the complete Help inventory and compare HTML pages using
the existing normalization for the UTF-8 BOM, fixed Designer DOCTYPE and
line endings. The same comparison SHALL apply to verified page slots of
rebuilt native Help. Attachments SHALL remain byte-for-byte identical and
the rebuilt native structure and other values SHALL match the source.

#### Scenario: The compiler adds the known HTML export prefix

- **WHEN** a whole exported help page differs from the native page only by the recognized export prefix or line endings
- **THEN** CRS recognizes the complete page as verified

#### Scenario: The compiler changes page content or an attachment

- **WHEN** content, an unsupported DOCTYPE, a required page, or any attachment differs from the native help stream
- **THEN** CRS rejects the exact proof for that resource

#### Scenario: Reloading the source Help adds a page BOM

- **WHEN** the compiled source Help differs from the native Help only by the recognized HTML envelope of a verified page
- **THEN** CRS accepts the source proof
- **AND** CRS rejects a change to an attachment payload, a page slot, or another native field
