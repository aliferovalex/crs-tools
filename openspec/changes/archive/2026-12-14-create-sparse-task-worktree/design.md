## Hypothesis

A linked sparse checkout from the validated environment tip should reproduce the same bytes as the pilot checkout for selected files. A changed mirror, unrelated materialized files, stale binding or missing associated files would disprove this.

## Decisions

Share environment settings and snapshot validation with sync. Use literal component-relative selections rooted at src, include the manifest, selected component roots and existing ancestor declarations. An object declaration includes its matching subtree. Do not infer cross-object dependencies. Allow explicit selection of Configuration.xml for new work. Reject stale expected commits, non-regular files, conflicting names and existing destinations. Create under the local Codex worktree root on a codex task branch. Enable sparse checkout before populating files and create the branch only after validating selection. Preserve existing work on conflict.

## Validation

Use isolated Git tests with synthetic CF and CFE data. Check the real Test mirror locally, verify materialized bytes, branch isolation, sparse paths and the storage refs. No remote operations.
