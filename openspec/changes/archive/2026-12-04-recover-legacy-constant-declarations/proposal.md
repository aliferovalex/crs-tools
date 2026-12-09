## Why

ibcmd-rs omits a legacy Constant declaration in KA, so CRS cannot read its XML or prepare edits against the saved native version.

## What Changes

- Recover the complete declaration through the existing ibcmd-rs export, using a scoped native projection.
- Preserve the original native object version and require unchanged generated type identities when preparing the edit.

## Capabilities

- Modify `python-repository-xml-reads`.
- Modify `python-local-preparation`.

## Impact

Python export recovery, native identity checks, and tests for addressed and workspace preparation.
