## Hypothesis

The existing task merge has the same inputs for BSL and XML. In a stable metadata declaration a unique direct property of a UUID-bearing object is a replaceable unit even when several properties share a line. Different property order, changes outside the selected elements, ambiguous identity or a changed namespace context would disprove that assumption.

## Design

Keep the same three-way pipeline for committed, staged and working bytes. Use the existing XML byte-range reader, expanded names and original complete property elements. Require a single MDClasses declaration and stable UUID, kind, identity fields, property layout and bytes outside replaceable values. Include nested metadata declarations only when their UUIDs and child structure are stable. Treat a structured property as one value. Reject duplicate keys, DTDs, malformed input, unsupported encodings and auxiliary data. Reparse and verify the assembled bytes. No fallback to line-based XML merging.

## Verification

Test different properties on one line, independent CF and CFE changes, competing edits, unsupported input and phase boundaries. Replay controlled divergences on real KA Test XML using isolated Git data. Inspect the worktree and index independently. Do not write to 1C.
