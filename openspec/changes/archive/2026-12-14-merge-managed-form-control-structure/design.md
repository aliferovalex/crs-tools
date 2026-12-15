## Hypothesis

In a sample of 60 KA Test forms and 60 extension forms all 6,539 active ChildItems entries have unique IDs and names within each active form. Match controls by stable ID, kind and name independently of parent. Check inherited BaseForm separately. Reused identities, losing bytes or choosing an arbitrary order would disprove safe integration.

## Design

Use the existing XML parser, byte ranges, property merge and Git integration. Index active child collections, separating stable identity from placement. Compute membership and destination with three-way comparison, validate deletions against the other subtree and resolve sequences using stable siblings. Treat new subtrees as exact source XML. Reject ambiguous insertions, incompatible moves, cycles and changes to inheritance. Project the three documents onto the verified hierarchy and merge the remaining property differences. Validate the resulting structure. Never fall back to line merging.

## Verification

Test edits of a moved control, independent additions and removals, same-parent reorder, sibling anchors, conflicts and Git state preservation. Reproduce in isolation using local CF and CFE XML from KA Test. Do not write to 1C.
