## Why

The stock compiler does not dispatch InformationRegister AdditionalIndexes
XML to its index encoder. Its accumulation register dispatch can encode
the same native index layout. Verified probes matched the Configurator
records byte for byte for populated and empty collections.

## What Changes

- Compile whole information register index XML through a temporary compiler
  declaration when resource_cf is absent.
- Connect the compilation to addressed, complete, and partial preparation.
- Keep whole-file reverse verification and the existing CF donor route.
