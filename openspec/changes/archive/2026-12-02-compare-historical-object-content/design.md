## Decisions

- Resolve the selected UUID at both repository version boundaries in a single descending pass over version descriptors. A deletion ends that side's lookup. Use the existing historical object exporter for XML and the existing snapshot comparer for native records.
- Expose `history.compare_object` for one UUID. Use `format=xml` by default and offer `format=native` without a compiler. Return file or stream metadata and textual diffs without returning complete text or base64 records. An unsupported XML export is explicit and can be followed by a native comparison.
- Use addressed reads under the current client context, validate both historical version UUIDs, and handle identical descriptors without fetching bodies. The XML exporter may read dependencies needed to resolve names at each historical boundary.
