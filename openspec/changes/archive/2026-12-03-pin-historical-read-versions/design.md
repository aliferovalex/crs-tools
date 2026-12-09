## History identities

Use the committed version headers to build a map of version numbers to UUIDs. Check it again after reading descriptors or content. For comparison, observe versions through the higher endpoint because resolving the earlier object state can read older revisions. For object history, observe the requested range up to the latest revision seen at the start. Later appends above the observed range and label edits do not change the map.

The protocol addresses historical reads by number. The checks detect observed changes in identity across the read and do not claim a server-side snapshot or lock. When an observed identity changes, return `history_changed` without a mixed result.

## CF publication

Check optional `expected_version_id` before requesting the archive. Keep the existing file receipt checks for number, UUID and root. After local construction, read the selected number again before the existing exclusive file publication. A removed or replaced version leaves the destination uncreated.

## Verification

Tests simulate changing version identities during descriptor reads and archive transfer, and appending a version above the observed range. A read-only MCP session against an isolated 8.5.1.1529 copy compared versions 19 and 20, read an object's history and verified CF 20 (20,356 bytes). The stale-UUID request was rejected before download. The proxy also observed successful history maintenance, lock, session and label reads. All 40 forwarded calls were reads.
