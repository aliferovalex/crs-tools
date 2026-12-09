## Why

On ibcmd-rs 0.9.0 a whole CFE tree with a renamed own report and unchanged UUID fails to load when the report has a default form. Renaming the verified native name before the compiler runs produces the requested whole tree and keeps the existing form and module records.

## What Changes

- Extend the existing CFE name projection to own form owners registered in the configuration.
- Verify relocated declarations and resources by their native identities, including the default form.
- Prepare an ordinary repository packet from the original CFE, with the original versions of unchanged descendants.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Rename an own CFE form owner without changing its UUID.
