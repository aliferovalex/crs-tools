## Evidence and hypothesis

A saved native CF creation packet concatenates an owner's class and name with the child's class and name. Stored paths can also use a separator. Addressed revision 6 data has nonempty service paths while complete archive records can have empty ones. Preserve the observed shape. In a controlled revision 6 archive with populated paths, changing a role and its rights, renaming a report alone or with a form edit, renaming both, and replacing the form all left stale names in written metadata.

## Decisions

Transfer the CF UUID and owner based projection to the CFE graph used during compilation. Verify the source class, parent and name before projecting. Keep originals for source versions, deletions and graph evidence. Reuse projected headers for the names and paths of written records and as parents for newly allocated descendants. A projected path by itself is not a reason to write an unchanged descendant. Do not invent a service path when an existing object lacks one.

## Falsification

Reject a wrong source path rather than updating an unrelated suffix. Test nested paths with and without a separator, missing paths, stale proofs and unrelated siblings. Replay the controlled packets with ibcmd-rs and compare changed objects, owners, native contents and captures. This only proves local preparation.
