## Why

Stock ibcmd-rs 0.7.0 can omit tables and search decorations in Designer-managed forms with root layout 59 even when the table already has revision 73.

## What Changes

- Extend the existing table profile to read these native records through stock ibcmd-rs.
- Preserve explicit form settings, table properties, columns, and binding paths.
- Verify that an XML edit can be prepared from the recovered form and loaded by Designer.
