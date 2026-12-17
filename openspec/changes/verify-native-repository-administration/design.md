## Evidence and verification

The installed 8.5.1.1529 library contains the names `forcingCancelRevising`, `rollbackVersions`, and `mergeVersions`. These names do not establish which command uses which parameters or whether one call covers multiple history operations.

Use an isolated repository with separately identifiable users, object revisions and tagged versions to capture native requests. First record each operation through a proxy that blocks writes. Any subsequent actual operation on the test repository requires approval of the concrete action. For history operations, record version numbers, version UUIDs, and labels before and after, then compare the affected CF snapshots. Record the first and last surviving versions.

Use `history.maintenance_preview` to collect the observed range and labels before a trial, and `locks.release_preview` to capture a specific object's owner, version, capture time and active session count. Compare the observed rows with the post-operation reads. Record the platform's permissions and semantics separately from these observations. The existing commit-capture proxy only holds placement requests. Use a read-RPC allowlist when recording administrative commands so unfamiliar methods are held for inspection.

Reuse authenticated Python transport, canonical plan digests, exact approval, and separate readback. A changed target invalidates its plan. Determine which concurrency checks the server can enforce before exposing operations. Read the resulting state after an uncertain outcome and avoid repeating the request.

## Observed so far

The [platform guide](https://1c-dn.com/download-trial/files/guides/developer_guide.pdf#page=1800) describes the visible effects of rollback, truncation and merge. The [repository rights section](https://1c-dn.com/download-trial/files/guides/developer_guide.pdf#page=1785) assigns administrative unlocking to Administrative functions and both rollback and truncation to Changing the version list. The guide does not establish wire parameters, merge rights or what happens to labels and version UUIDs on merge.

On an isolated 8.5.1.1529 copy, the local proxy accepted authentication, version listing and object statistics for the expected alias. MCP read 23 versions and confirmed all three preview ranges. The copy had no locked objects. The Configurator opened, but its window could not be activated for the menu actions. No administrative mutation request was observed or forwarded. The matching request shapes and server readback remain to be verified.

## Review target

Both read-only previews return the authenticated profile, address, repository alias and UUID, platform, and login under `target`. This is the same public identity used for approval of existing version labels. The preview digest includes the target and observed state. Binding identifiers and password data are excluded. Pagination still has no effect on the digest.

The required mutation evidence remains separate from the preview. Do not treat the digest as write approval until the native request and exact effect are verified.

The isolated 8.5.1.1529 test copy contained 23 versions. Through MCP, rollback to version 20 showed versions 21–23, truncation to version 2 showed version 1, and merge of versions 21–23 showed all three revisions. The historical CF of version 20 was exported through MCP and loaded by Configurator into a separate file infobase. The existing lab capture was inspected twice through read-only calls and had a stable digest. Tests on HTTP and TCP also cover target changes, stable pagination, and capture changes during inspection.

Configurator opened a test infobase, but the desktop could not bring the window forward to invoke the administration actions. The proxy logged read traffic only. The native write calls, permissions and actual resulting state for release, rollback, truncation and merge remain open.

## Decisions

### Reuse and removal

Reuse the existing preview, history and capture readers. The read-only CLI and MCP checks covered native requests on fixtures, history paging, target identity, and a capture changing between reads. No replacement of write code is justified by these results. Keep execution unavailable until a separately approved isolated experiment proves native request, permissions, concurrency behavior, and readback. The preview digest alone does not grant permission to execute.
