## Hypothesis

A verified mirror plus the effective Git delta suffices to feed existing addressed preparation for CF and existing module preparation for CF and CFE. A difference caused by sparse checkout alone, a different target profile or a different prepared revision disproves this transfer.

## Decisions

Reuse the update preview for ancestry, binding and conflicts. Keep local edits relative to the merge base separate from incoming paths. Probe repository heads by default. Offline comparison is explicitly marked. Bind review to the commits, environment, task, paths and exact bytes.

Read changed files from the checkout, falling back to committed blobs for sparse paths. Prepare only one component. Use the existing addressed APIs for modules and CF objects. For complete extension edits overlay changes on the verified component tree and require the base CFE. Reject ambiguous omissions. Recheck inputs and the prepared binding before reporting success.

## Validation

Exercise isolated Git fixtures, read-only previews and an existing Test snapshot. Check divergence, changed files, selection across components and stale packets. No writes to 1C.

## Results

The local Test worktree was clean against the eight-component mirror. Isolated replay used actual object declarations and BSL from Test CF 521 and an extension at 939 with synthetic native snapshots. Local MCP and CLI dispatched to the real compiler. Each sealed packet changed one stream. A separate regression passed the relocated review and packet to the normal planner with a simulated read-only inspection. Sparse XML input, stale reviews, unintegrated changes, wrong repository and concurrent edits were checked independently. Multi-owner module groups must select one of their owners as the addressed anchor.

The live head comparison returned blocked profiles in this runtime. No successful live freshness check or server placement is claimed.
