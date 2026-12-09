## Why

ibcmd-rs 0.7.0 reads functions in an external data source, but rejects compiling a nonempty collection. Keep the existing XML and source binding while allowing a donor CF to supply the native function collection.

## What Changes

- Allow resource_cf with the whole declaration of an addressed external data source with changed functions.
- Support both editing the collection of an existing source and supplying the collection of a new source.
- Validate the donor root, registration and function identities, then compare the full assembled export.

## Capabilities

- Modify python-local-preparation.
