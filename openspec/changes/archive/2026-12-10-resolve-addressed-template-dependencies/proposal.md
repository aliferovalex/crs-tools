## Why

The addressed template compiler can preserve and remove existing relations. A new named reference to an already registered object currently fails because the ordinary snapshot context includes only the previous dependencies.

## What Changes

- Discover referenced declaration providers from complete template XML through the existing typed reference reader.
- Resolve each provider against the native collection of its class in the addressed extension, using descriptors pinned to the same revision.
- Use the resolved bodies in the existing compiler and graph reconciliation. Distinguish built-in style names from stored StyleItems using the verified registry.
