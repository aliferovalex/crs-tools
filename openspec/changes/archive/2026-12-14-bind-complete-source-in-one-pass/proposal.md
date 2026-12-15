## Why

Complete preparation decodes every supplied snapshot twice before compilation. The first pass collects source descriptors and checks original versions. The next pass checks CF bodies and streams. A byte substring test on the root service record also accepts a different root UUID if a second field contains the expected value.

## What Changes

- Separate source binding from compilation. Collect original descriptor paths and verify each selected snapshot body in one pass.
- Reuse the canonical CF root reader for complete preparation and cache inventory validation.
- Check stored external records one at a time. Preserve independent archive and manifest checks in extensions.

## Impact

Python internals for full CF preparation and local cache verification. No change to CLI, MCP, packet shape, repository calls or CFE compatibility.
