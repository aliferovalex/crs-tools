## Request and result

Add the optional `content` field to `history.compare` and its MCP tool. It accepts `xml` or `native`. The existing version direction, descriptor fields, ordering and offsets remain in use. Content mode defaults to ten rows. Each row on that page adds its comparison under `content`; the response identifies the two version UUIDs. An exporter limitation is reported on the affected row with the existing object-comparison status.

## Reading

Reuse descriptors already selected for the two endpoints. Fetch addressed snapshots and required XML context for that page only, sharing the request's snapshot cache. Read version identities up to the higher endpoint before and after the operation to reject reused or removed historical versions without rejecting a new commit above the comparison range.

## Verification

The TCP MCP test compares a page of two changes with the endpoints reversed and checks that only the selected object is fetched. The HTTP MCP test checks that a replaced version rejects the comparison, including on an empty page. The lab comparison of versions 20 and 22 returned two separate pages. The first matched the one-object tool in both modes. The configuration root on the second page returned the ibcmd-rs `metadata_source.unknown.malformed.legacy_option_none` error in XML mode and one changed record in native mode.
