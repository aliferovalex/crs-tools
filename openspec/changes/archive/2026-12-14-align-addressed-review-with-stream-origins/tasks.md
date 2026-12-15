## 1. Review and verification

- [x] 1.1 Reproduce misleading file edits for swapped owners and isolate the difference from packet selection.
- [x] 1.2 Share relocation review logic and preserve omitted member and native-only evidence.
- [x] 1.3 Check addressed and partial packets with the real compiler, run adjacent regressions, update the matrix and validate specifications.

## Evidence

The change passed strict validation. All 21 focused checks, 100 adjacent regressions and five module map checks passed without skips.

The local compiler 0.9.0 preserved both streams on a pure swap. When one schema adopted the destination bytes, only its own stream had a replacement payload. Removing a member whose path was reused produced a removal and an independent incoming move. No repository write was performed.
