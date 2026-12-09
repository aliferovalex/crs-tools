## Why

Existing owned managed forms in extensions can carry generated reference types. The CFE packet route currently refuses the resulting stream changes because it only verifies relation edits for common forms.

## What Changes

- Verify relation edits for existing owned managed forms using their declaration, native class and registered parent.
- Reuse whole-form validation and keep unrelated repository records and relations intact.

## Capabilities

### Modified Capabilities

- `partial-xml-change-planning`
