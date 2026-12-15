## Why

Combining an existing own managed form with a second resource currently falls back to main configuration parsing and fails on the extension root. The full extension compiler accepts the same source. A reference-only rename, a layout edit and an embedded BSL edit all need the same stream ownership decision.

## What Changes

- Include explicitly submitted managed forms in grouped addressed CFE preparation.
- Retain omitted form companions from verified source records. Validate the source registration, resource bindings and native dependencies using the existing CFE verifiers.
- Compare grouped results with full compilation for retained and edited consumers.

## Impact

Local addressed preparation and review for extension repositories. No protocol change or repository writes.
