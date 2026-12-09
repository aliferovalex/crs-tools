## Why

The CLI and MCP can inspect locks and restore historical content in a new version. The Configurator also provides administrative removal of someone else's lock and operations on the repository history itself. These need independent protocol and state verification.

## What Changes

- Capture the Configurator request shape and response for each operation on a separate test repository.
- Establish the required permissions and the exact effect on capture ownership, version numbers and UUIDs, surviving content, and labels.
- Add only verified operations to the Python transport and expose their preview and apply through CLI and MCP.

## Capabilities

### Modified Capabilities

- `python-repository-locks`: plan and verify administrative release of a selected lock.
- `python-repository-history`: plan and verify native version maintenance.
