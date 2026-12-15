## Why

Designer accepts an adopted external data source in CFE, but CRS's lifecycle
gate rejects it even when a verified native donor supplies the declaration.

## What Changes

- Allow the existing verified root adoption path for external data sources.
- Preserve the source's binding, generated type identities and native body.
- Document the native donor route and the observed compiler boundary.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: verified adoption of an external data source.

## Impact

Local CFE preparation, graph verification and documentation.
