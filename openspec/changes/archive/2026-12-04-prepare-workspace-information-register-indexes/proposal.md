## Why

The addressed workflow can already prepare an information register's whole
AdditionalIndexes.xml from a matching CF. Add the same option to complete
and partial XML workspaces so that other local edits can use the same packet.

## What Changes

- Accept resource_cf for represented information registers in XML workspaces.
- Retain the supplied stream bytes and validate the final whole index file.
- Support updating and adding the resource, including creation of a registered
  information register with the resource in the same packet.
