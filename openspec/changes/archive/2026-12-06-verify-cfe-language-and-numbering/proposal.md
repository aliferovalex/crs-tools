## Why

With canonical root registrations, ibcmd-rs 0.7.0 compiles and round-trips
own languages and document numerators in CFE. CRS currently rejects these
classes before preparing their repository records.

## What Changes

- Admit verified languages and numerators through the existing root
  collection lifecycle.
- Verify language codes, numbering properties and their native assignments.
- Preserve unrelated objects and prevent removal of a referenced UUID.
