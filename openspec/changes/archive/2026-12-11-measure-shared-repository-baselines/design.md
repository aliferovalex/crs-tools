## Context

CRS already binds incremental CF updates and Git snapshot history to a repository identity. Different source branches can share a bare Git object database and retain independent provenance. The native cache's within-repository equality rule does not establish cross-repository byte identity by itself.

## Decision

Pin every profile independently and verify the terminal version after reading its inventory. Use an existing verified export at the same revision where available. Bind each source reference to its selected endpoint, repository identity and revision. Cloned repositories can retain the same repository UUID and diverge independently. Make review worktrees detached at the verified commit. Preserve partial export coverage explicitly when it is needed for review. A partial export does not establish a complete preparation baseline.

Count bodies and streams separately. Verify owner registration and UUID correspondence before matching. Confirm reuse with byte evidence. A packed stream with a supported content hash can be confirmed against the target token. A body with only a matching native version token is a candidate until byte identity is established. Use known packed record lengths for byte totals and label unknown sizes. Report additions, removals and changed tokens separately.

## Verification

Check that worktrees point to the recorded commits and share the same object database. Compare two snapshots with one common stream and one divergent entry. Verify that a missing export entry and an equal body token without byte evidence remain visible in the report. Validate the OpenSpec change and run the pilot with the named profiles in read-only mode.

## Pilot Result

The three repositories shared a repository UUID and configuration root but had distinct revisions. All used revision 5 metadata. Their matching tokens identified roughly 2.91 GiB of candidate packed payload per additional repository. Exact XML and BSL reads from three selected modules established a usable review sample. Git showed one changed BSL file in the development snapshot, and the test and release versions of the sample matched. Disk capacity limited each worktree to the verified sample.
