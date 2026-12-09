## Why

The managed form exporter in ibcmd-rs 0.7.0 rejects a legacy revision 4 column group property record. This prevents reading the complete layout, including forms that otherwise support conditional appearance with Filled.

## What Changes

- Recognize the witnessed revision 4 column group and project its implicit default into the layout accepted by the stock exporter.
- Compose this projection with the existing form and conditional appearance recovery.
- Verify complete XML and package preparation on the recovered forms.
