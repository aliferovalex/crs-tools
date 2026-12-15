## Hypothesis

A stable regular BSL path in a CF or CFE snapshot has the same line merge semantics across owner types. The existing Git tree merge handles independent files. Overlapping edits, losing the index/worktree split or changing bytes outside edits would disprove safe reuse.

## Decisions

Use the common ancestor for committed work. Reapply the index relative to the old task commit, then the working file relative to the old index. Use byte-preserving UTF-8 lines and base-relative edit ranges so adjacent replacements can merge. Refuse ambiguous overlaps, binary data, missing paths, aliases and type changes. Leave non-module conflicts unchanged. Report auto_merged separately from conflicts and changed. A pending sync is still provisional.

Preview must not change the checkout. Plan every path before applying. Reuse Git's tree merge for task commits and only replace independently verified blobs. Guard local edits during integration with an isolated index and checked worktree updates. Keep the sparse selection and do not stage unrelated changes or create a stash.

## Verification

Run Git regressions covering both components, dirty layers and conflicts. Replay the pinned KA Test mirror change in isolation, comparing the resulting bytes and checking that source branches remain unchanged. No writes to 1C.
