## Why

Revision 6 stream reuse was verified on an isolated repository. The CLI needs a regular native refresh operation to assemble a CFE baseline from a pinned repository and a compatible local cache.

## What Changes

- Add a read-only `workspace.refresh` operation for native CFE baselines.
- Use a same-root CFE as a manifest template and packed stream candidate. Optionally use its verified native archive to recover the exact repository packing.
- Download all target bodies and only the streams whose packed content is missing or different. Report the reused and fetched streams.

## Capabilities

### Modified Capabilities

- `shared-repository-baseline-audit`: Promote the verified revision 6 stream reuse route to native CFE refresh.

## Impact

Python CLI, CFE image assembly and read-only snapshot handling. The resulting CFE can be used as the baseline for existing extension preparation.
