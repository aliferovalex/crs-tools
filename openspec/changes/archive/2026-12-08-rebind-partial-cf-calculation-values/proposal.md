## Why

The full CF and CFE routes rebind calculated items after a UUID replacement.
With a partial CF baseline, a workspace containing only the provider produces
a compilation that leaves the consumer stream bound to the previous UUID.

## What Changes

- Discover consumers by their native calculation plan and item identities.
- Include their verified frozen resources in the existing partial compilation.
- Verify the exact translated links again when binding the package.
