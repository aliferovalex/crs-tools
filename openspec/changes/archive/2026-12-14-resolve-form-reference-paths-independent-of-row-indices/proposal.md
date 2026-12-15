## Why

With the same generated document type and the same catalog reference in a common form, an indexed column path produces a strong link to the catalog while the equivalent unindexed path loses it. The compiler emits the same section, column and terminal component in both paths. A direct reference field also loses the dependency. The field shortcut separately rejects valid self-reference paths even though the native resolver already recognizes them.

## What Changes

- Resolve proven native crossings on a main object independently of whether it belongs to the form or has a row index. Verify XML names against native chains, preserving the row index when present.
- Reuse the same path rules for self-reference segments with a stationary registered owner whose declaration cannot be exported.
- Check link retention and removal with real local CF compilation.

## Impact

CF form preparation and shared path verification. No change to platform admission, CFE ownership, repository writes or compiler version.
