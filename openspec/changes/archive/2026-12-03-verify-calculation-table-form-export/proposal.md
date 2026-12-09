## Why

ibcmd-rs 0.7.0 writes managed calculation forms with standard table bindings. On export it can print the table control name in a column's DataPath, producing source that cannot be recompiled and causing whole-file verification to reject valid layout edits.

## What Changes

- Recover the canonical standard table column paths from independently identified native controls in the CF export.
- Apply the same proof to addressed source export when the owner and stream are available.
- Verify a whole managed layout edit against the complete XML tree and in Designer 8.5.1.1529.
