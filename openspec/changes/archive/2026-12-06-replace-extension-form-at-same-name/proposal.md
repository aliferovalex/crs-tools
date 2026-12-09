## Why

ibcmd-rs 0.9.0 rejects a CFE form replacement when its name and XML path stay the same but its UUID changes. A temporary native name for the old UUID lets the compiler process the final target as removal and creation.

## What Changes

Use the existing CFE native-name projection for own form replacements, retain the original inventory for the repository packet, and verify native owner registration and default-form assignment even when their XML spelling stays the same.
