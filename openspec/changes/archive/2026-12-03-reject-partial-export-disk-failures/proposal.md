## Why

The KA dev export continued after Windows returned disk-full errors for
thousands of individual entries. ibcmd-rs used the same aggregate diagnostic
as it uses for unsupported entries. The partial baseline also discarded the
compiler report when later validation rejected the export.

## What Changes

- Stop partial export processing on a disk-full diagnostic and leave the
  previously published XML baseline selected.
- Save the compiler report in the candidate directory before validation.

## Capabilities

### Modified Capabilities

- `partial-xml-change-planning`
