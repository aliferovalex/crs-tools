## Why

After a rename, another command can occupy either endpoint. At a reused path the content can remain byte-identical while a command stream is added or deleted. Direct extension load can also leave an orphan stream when the previous command disappears.

## What Changes

- Reuse the verified owner and command inventory for arrivals, departures and moves at occupied paths.
- Remove displaced streams in the checked intermediate compilation and verify each endpoint against its own export.
- Distinguish dropped and created modules in complete review even when the path and content match.

## Impact

Local complete XML planning, CFE compilation, packet verification and review. No repository write or approval policy changes.
