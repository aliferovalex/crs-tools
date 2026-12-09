## Why

The CLI and MCP can list all versions or read the history of one object. Repository users also need the Configurator-style version list narrowed by object and configuration release while retaining the other version filters.

## What Changes

- Add optional object UUID, exact configuration release and inclusive version bounds to `history.versions`.
- Use only version headers and metadata change records to find matching revisions, including deletions.

## Capabilities

### Modified Capabilities

- `python-repository-history`
