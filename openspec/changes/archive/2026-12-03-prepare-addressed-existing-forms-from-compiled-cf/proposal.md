## Why

Addressed preparation accepts a compiled donor for a new form. An existing
form still requires the stock layout writer, even when the caller provides
the desired layout from a local native CF.

## What Changes

- Accept a compiled donor for whole changes to existing managed forms.
- Verify the donor against the pinned native snapshot and the validated
  target layout and module, then bind the result to the addressed packet.
