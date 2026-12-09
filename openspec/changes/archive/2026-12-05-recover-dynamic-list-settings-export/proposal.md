## Why

ibcmd-rs 0.7.0 omits the whole Configuration.xml when DynamicListsUserSettingsStorage contains a UUID. A valid configuration then cannot supply a complete XML starting point.

## What Changes

Recover the XML property from a verified native reference and export the whole Configuration.xml with its original index binding. This establishes readback and initialization for a later write-side translation.

## Capabilities

- python-repository-xml-reads
- complete-xml-change-planning
- partial-xml-change-planning
