## Why

In complete XML preparation, indexed load and overlay can miss a newly added form attribute. Full bootstrap can still reject the configuration because an unrelated, unchanged form has a layout that ibcmd-rs cannot reconstruct.

## What Changes

- Rebuild changed existing form streams through the existing scoped constructor when only form layouts and their modules remain to compile.
- Preserve unrelated native records, including resources already prepared by a scoped pass.
- Apply verified staging to edited form layouts if stock full bootstrap remains necessary.

## Capabilities

### Modified Capabilities

- `complete-xml-change-planning`
