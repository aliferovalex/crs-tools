## Context

An exchange of existing command names works by temporary removal of the displaced streams. A rename followed by addition at the source fails physical diff checks. A rename onto a deleted command and replacement under the same name can both leave opaque records.

## Decisions

Pair modules by stable owner and command UUID in each snapshot. Compare occupancy on each side, including one-sided command lifetimes. A displaced old stream must be absent in the intermediate CFE and unrelated streams must stay intact. Retain the native ownership, reference and companion checks for module edits. Verify added and removed keys against their respective exports. Keep path conflicts invalid within either snapshot. Review a new command at a removed command's path as deletion and creation. Keep names and moves of stable commands in the existing plan format.

## Risks

A confirmation based solely on unchanged path bytes could hide a stream replacement. Explicitly test identical bytes and require both sides of any replacement to be explained.
