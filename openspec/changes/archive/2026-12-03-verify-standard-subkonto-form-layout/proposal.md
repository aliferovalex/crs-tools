## Why

Designer emits an explicit nil row filter on the standard subkonto table. ibcmd-rs 0.7.0 omits that default while compiling an existing form with the correct native column paths. Whole-file verification currently rejects that lexical omission.

## What Changes

Use the existing exact empty-filter comparison for managed forms of charts of accounts and verify the edited form against independent Designer export.
