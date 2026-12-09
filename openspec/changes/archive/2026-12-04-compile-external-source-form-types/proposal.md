## Why

Stock ibcmd-rs 0.7.0 rejects a qualified external data source type while compiling managed form XML. It can write the same platform type through its explicit TypeId route. It also emits explicit TypeIds for these references during export.

## What Changes

- Resolve qualified external type names for temporary managed form compilation against the selected metadata declarations.
- Recover names from verified native external data source registrations during the inverse export.
- Keep independent verification of the full submitted form and its reference dependencies.
