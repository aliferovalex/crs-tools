## Why

ibcmd-rs 0.9.0 drops native owner properties when compiling an adopted business process or task. Its scoped export of the main process also requires a Task declaration unless the inherited assignment is projected out.

## What Changes

Reuse the verified owner projection and native registration for a first adoption with adopted attributes, tables and columns. Preserve the BusinessProcess.Task assignment in the main configuration and validate its binding before preparation.
