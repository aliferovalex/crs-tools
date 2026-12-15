## Why

Development and review use several independent repositories for closely related 1C configurations. Full downloads and exports repeat work before the agent can inspect a target revision.

## What Changes

- Pilot one local bare Git repository with a separate source reference and pinned worktree for each selected 1C repository.
- Compare pinned native inventories and report which records can be reused, which are candidates and which require a read.
- Record the evidence needed before implementing automatic cross-repository downloads.

## Capabilities

### New Capabilities

- `shared-repository-baseline-audit`: Read-only validation of Git snapshots and native reuse across related repositories.

## Impact

Local Git snapshots, worktrees and the baseline audit. Repository access is limited to read operations. Automatic delta downloads are a subsequent change.
