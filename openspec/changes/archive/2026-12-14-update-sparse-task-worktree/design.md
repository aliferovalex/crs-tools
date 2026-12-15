## Hypothesis

A verified mirror commit and the task's common ancestor are enough to integrate independent changes using Git. Lost unstaged or staged edits, an expanded checkout, applying to another environment or moving the task on a conflict would disprove this.

## Decisions

Use the environment registration and task directory conventions from workspace.create. Preview by default, reporting unpublished component versions separately from known local paths. With dry_run=false refresh through the existing synchronizer, then check the actual published paths. Offer sync=false for an explicitly local run. Guard optional expected mirror and task commits. Revalidate the task and mirror before integration. Compare tracked and untracked paths, including deletions, against incoming paths. Treat different concurrent changes to the same file conservatively as conflicts. Identical committed content is safe. Do not stash or reset. Integrate with fast-forward, preserving divergent task commits through an explicit two-parent merge when required. Never include dirty files in that commit.

## Reuse of the published partial CF

The Test delta contains a changed module stream with unchanged native body and XML. An entire CF export is expensive and can require substantially more local space than the task checkout. Use the existing delta planner and scoped XML reader when a partial baseline proves the exact previous mirror index. Require unchanged owner and stream membership, unchanged native bodies, complete identical sets of exported paths and only BSL differences in changed streams. Reject stale bindings. Other changes continue through the existing export path. Git stages verified replacements against the prior tree in a private index. This updates the Git mirror only, without marking the native cache current.

## Validation

Test local Git snapshots, staged, unstaged, untracked and committed changes, a stale tip, wrong environment, preview, repeated update and conflicts. Read KA Test with its read-only profile and verify the actual worktree and storage references independently.
