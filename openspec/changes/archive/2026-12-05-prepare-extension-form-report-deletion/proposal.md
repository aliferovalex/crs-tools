## Why

ibcmd-rs 0.7.0 produces a verified CFE delta when a root report or common managed form is removed, but CRS currently limits stored object lifecycle preparation to common modules.

## What Changes

- Accept verified deletion of root reports and common managed forms using the existing CFE preparation route.
- Reconcile all affected root collections in one packet with the exact removed native records.

### Modified Capabilities

- `partial-xml-change-planning`
