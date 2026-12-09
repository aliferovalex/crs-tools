## Why

Addressed editing of whole ExchangePlan Content.xml currently needs the compiler to export each selected participant declaration, even if it is only a membership reference whose UUID is verified in the repository graph.

## What Changes

- Allow an addressed ExchangePlan Content.xml to bind verified existing native participants whose declarations cannot be exported.
- Reuse the native registration reader, temporary declaration builder and compiled membership checks from partial preparation.
- Keep the fallback confined to participants used as references, and retain actual submitted and source records for selected owners.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Addressed exchange-plan compilation from pinned snapshots.

## Impact

Addressed lifecycle preparation and compiler-only metadata context. No full configuration download is required.
