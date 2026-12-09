## Why

ibcmd-rs 0.9.0 rejects replacing the subkonto provider of an existing own
CFE chart of accounts, including when both characteristic types charts are
registered and the target predefined rows refer only to the new provider.

## What Changes

- Reuse the chart settings projection and predefined CF compiler.
- Verify the assignment against both native declarations and reconcile the
  graph through the existing scalar assignment route.
