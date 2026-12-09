## Hypothesis

All current preparation routes use the common graph builder and project written and retained descriptors from the same verified headers. The graph's target inventory matches the requested non-deleted objects plus unchanged forms that are explicitly omitted from the request. The graph presence section marks only explicitly removed UUIDs as absent.

## Decision

Read the graph record during the existing packet extraction and retain the current record size limit. Iterate the descriptor, parent and presence maps without constructing a tree of every descriptor. Compare the reviewed UUIDs, names, positions, parents, owners and full native versions. For an omitted form compare the identity and position carried in the existing form proof. Preserve packet and storage validation.

## Verification

Use packets from ordinary preparation and confirm that a mismatch between the reviewed target and the graph is rejected. Cover a graph UUID marked for removal and a legitimate unchanged form or language outside the written payload. Check the same requirement across main configuration and CFE preparation.
