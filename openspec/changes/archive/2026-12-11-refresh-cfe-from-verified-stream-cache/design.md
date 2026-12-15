## Decision

Reuse the existing pinned context, addressed snapshot batching and CFE container verification. The CLI accepts a compatible CFE from the same configuration root, an optional native archive bound to that CFE, and a new output file. The template supplies the CFE manifest structure. The target inventory defines the final record set, bodies, stream ownership and stream versions. A body revision does not affect an independently registered stream's eligibility.

Recompute SHA-1 over each candidate's exact packed bytes. Download unmatched streams using the pinned target descriptors and verify the returned keys and hashes. Use lazy file-backed record readers when writing the assembled image. Verify the output before publishing it, recheck the selected target revision, and preserve the source files. A template with a different storage format is rejected. Known collection feature flags are derived from the refreshed root.

The existing CF/XML workspace initialization remains the entry for main configurations. Native CFE refresh produces a compatible full CFE even when XML export coverage of a particular extension is incomplete.

## Verification

Check a stream hit, a changed stream, an owner body fetched without its reused stream, and an incompatible template. Run the public CLI on a disposable laboratory copy and audit requested and returned stream keys. Verify exact packed hashes and compare decoded records with the saved Configurator export.

## Result

The public CLI refreshed the isolated revision 6 extension. It read 1,804 bodies and one stream and reused 743 streams representing 6,040,031 packed bytes. The measured target traffic contained no full-version request. All 2,548 decoded records matched the saved Configurator export. The Configurator also loaded the standalone CFE in a new local information base. The original source and target data were preserved.
