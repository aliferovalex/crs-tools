## Decisions

Resolve `Ext/Form/Module.bsl` to an existing managed-form stream using the
snapshot class and native route table. The indexed cf load contains the exact
source module text under a temporary path and binds that path to the stream
key. The native form layout never becomes a compiler input file.

Verify the existing source hash, output module, surrounding native bytes and
fragment inventory. Keep the existing single-stream packet construction,
descriptor verification and no-op behavior. History restoration reads the
same slot from the requested historical snapshot.
