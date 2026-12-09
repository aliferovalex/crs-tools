## Why

ibcmd-rs 0.9.0 rejects a change that creates a characteristic types chart
and reassigns an existing CFE account chart to it in the same XML load.
It also rejects the combined case where the previous provider is removed.

## What Changes

- Materialize newly assigned providers in a verified intermediate CFE with
  their surrounding declarations and predefined data.
- Reuse the retained-provider assignment route to build the final CFE and
  derive a single placement package against the original base.
