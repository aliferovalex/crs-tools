## Why

Resource planning currently compares every file against every source and destination stream. On a local synthetic CF input of 120 catalogs, planning 618 files performed 741,600 route checks. Several phases also independently parse the same declarations, even when the input snapshot is unchanged.

## What Changes

- Limit resource ownership candidates to primary files, module binaries and matching companion directories.
- Reuse the existing compound route and ownership checks on every candidate.
- Share verified XML declaration results within a single local discovery pass while keeping final validation and replay independent.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Preserve complete source and target bindings with bounded candidate lookup and snapshot-local declaration reuse.

## Impact

Shared Python resource planning and sparse CF input discovery. No new public interfaces, cache files or changes to protocol behavior.
