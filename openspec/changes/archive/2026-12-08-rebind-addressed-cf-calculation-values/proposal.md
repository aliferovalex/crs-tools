## Why

Addressed preparation rejects a valid UUID replacement in a predefined
calculation provider because it compiles only the provider. The full CF,
partial CF and CFE routes already identify and recompile these consumers.

## What Changes

- Discover calculation consumers using the existing plan and item identities.
- Include their verified addressed XML through the existing resource route.
- Reuse the native table checks and accept explicitly submitted resource edits.
