## Why

The addressed compiler export treats selected adopted templates as records of a main configuration and fails to discover them. Reading these records should use the existing extension reverse exporter on verified repository snapshots.

## What Changes

- Export whole declarations and resources of addressed adopted templates from a temporary extension built from verified records.
- Read the registered default language when the scoped extension needs it.
- Retain the existing ownership, companion and completeness checks.
