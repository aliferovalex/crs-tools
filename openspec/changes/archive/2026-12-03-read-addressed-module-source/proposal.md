## Why

Single-module preparation requires the exact source SHA-256. A managed form
can have editable native BSL even when ibcmd-rs cannot export its layout.
The public read interface currently makes the caller decode that native
stream to obtain the source.

## What Changes

- Add `modules.read` in the CLI and MCP for existing standalone and managed-form modules.
- Return the exact UTF-8 source and its preparation hash, with optional local file output.

## Capabilities

### Modified Capabilities

- `python-repository-object-reads`
