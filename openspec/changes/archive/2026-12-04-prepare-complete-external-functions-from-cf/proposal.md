## Why

The complete XML workspace cannot prepare changes to nonempty external data
source functions because ibcmd-rs 0.7.0 cannot compile those declarations. The
addressed route already accepts a local CF as a source of compiled functions.

## What Changes

- Accept the existing resource_cf input for changed functions in a complete
  ExternalDataSource declaration, including a newly registered owner.
- Compile the other declarations through ibcmd-rs, and verify the assembled CF
  against the complete target XML.
- Report the selected function collection hashes.
