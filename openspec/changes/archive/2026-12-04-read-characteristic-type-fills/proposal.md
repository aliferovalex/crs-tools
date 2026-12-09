## Why

ibcmd-rs 0.7.0 reads the ValueType standard attribute of a chart of characteristic types only when its typed FillValue is empty. The KA witness stores a nonempty Boolean TypeDescription there, and Designer exports the whole declaration.

## What Changes

Recover a verified typed ValueType FillValue in ordinary and indexed reads. Use ibcmd-rs to render its stored TypeDescription and prepare changes to it and to the surrounding chart declaration.

## Capabilities

- Modify `python-repository-xml-reads`.
- Modify `python-local-preparation`.
