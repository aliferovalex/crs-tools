## Why

The CLI and MCP expose current locks and sessions by UUID. Operators who know a repository login must currently fetch users and match identifiers manually before deciding which lock or session to inspect.

## What Changes

- Allow an exact, case-insensitive repository login filter on lock and session queries.
- Optionally return repository logins for the owners on the requested page.
- Keep both calls read-only and preserve the existing UUID filters and default response.

## Capabilities

### Modified Capabilities

- `python-repository-locks`: identify lock and session owners by repository login.

## Impact

Affects JSON CLI arguments, MCP schemas, and the shared read-only query implementation.
