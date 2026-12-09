## Verified behavior

On the inspected 8.5.1.1529 CF, changing the native root field at slot 42 from empty to `CRS` changed its stock export from supported to opaque with `object_code_missing`. On a disposable copy, moving the value to slot 2 and clearing slot 42 made stock ibcmd-rs 0.7.0 export the root declaration with `NamePrefix=CRS`. Designer reads the native form with the value at slot 42. A stock whole-tree load trial rejected the edited declaration and a separate standalone resource, so there is no verified whole-tree preparation route yet.

On a second CF without the standalone resource and with an initially empty prefix, a stock indexed load rejected both a NamePrefix-only edit and a Vendor-only control edit at Configuration.xml. The load mismatch is broader than the native prefix placement issue. Continue with the proven compiler bootstrap and native token transfer for the affected root properties while retaining whole-file verification.

## Approach

Keep the authenticated native CF and its digests authoritative. If the stock exporter requires a different representation, confine it to a disposable file-backed CF. Verify the resulting root XML against the native UUID and NamePrefix. Check that the generated index is bound to the temporary CF before rebinding it to the native source. Preserve stock record identities and the unrelated source slot when translating the compiled prefix to the verified native field. Check the complete XML again from the resulting native CF.

Test a single-field root edit on a complete CF without standalone resources, a sibling property edit with a retained prefix, and a combined XML change. Keep addressed, partial and complete preparation paths consistent. Test both populated and empty prefixes with the verified 8.3.27 and 8.5.1 root profiles.

Designer 8.3.27.2342 and 8.5.1.1529 each loaded three CF images reconstructed after whole XML preparation. Their exports confirmed setting the prefix, keeping it during a Vendor edit, and clearing it. The 8.3.27 path also exercised an empty repository configuration and verified that an indexed read preserved the source CF digest. On lab, a fresh Python MCP process read the whole root declaration and prepared a local NamePrefix and Version diff against the same source revision.
