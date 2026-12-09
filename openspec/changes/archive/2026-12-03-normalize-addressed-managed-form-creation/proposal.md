## Why

Addressed preparation rejected a new owned form with valid prefixed `Form.xml`. ibcmd-rs 0.7.0 selected the older native form layout and added window and grouping properties that were absent in the submitted file.

## What Changes

- Reuse verified XML staging when compiling new managed forms in addressed preparation.
- Keep full-resource reverse verification and the previously validated case with explicit layout properties.
- Record the compatibility-mode check on full XML carried out using Configurator 8.5.1.1529.

## Capabilities

### Modified Capabilities

- `python-local-preparation`
