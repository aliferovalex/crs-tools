## Why

Stable stored UUIDs can keep their references when a catalog, form or role changes name. A whole configuration and a submitted edited resource can still contain the former paths in Subsystem Content or the home page and fail compilation.

## What Changes

- Update retained Subsystem Content references by their verified native positions.
- Update retained home page form paths and per-form role selectors from their native rows.
- Preserve explicit changes to membership and home page layout through whole-file compilation.

## Capabilities

### Modified Capabilities

- `complete-xml-change-planning`
- `partial-xml-change-planning`
- `python-local-preparation`

## Impact

Python reference projection and native home page readers.
