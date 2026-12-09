## Why

Stock ibcmd-rs 0.7.0 exports chart-of-accounts tabular sections, but omits their native collection when compiling it from XML. CRS therefore cannot prepare valid additions or edits from the submitted declarations alone.

## What Changes

- Compile whole chart-of-accounts tabular declarations with a stock encoder that emits the verified native section and column layout.
- Keep the actual chart, its collection identity, and its remaining native records in the packet. Check the complete submitted XML through the existing inverse verification.
