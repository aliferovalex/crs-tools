## Why

Designer accepts an additional adopted CFE language while the default language
remains aligned with the main configuration. CRS rejects first adoption of
the language even after successful compilation and reverse export.

## What Changes

- Use the common root adoption path for languages.
- Verify the native binding, root registration and retained language versions.
- Verify the inverse removal and preserve the default language in both plans.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: first adoption of an additional CFE language.

## Impact

Local CFE lifecycle verification and packet construction.
