## Decision

Check the source cache generation and pin the target repository by endpoint and revision. Select local packed streams by target owner registration and stream key. Recompute SHA-1 over the local packed payload and compare all 20 bytes with the target version. A missing or mismatched record is downloaded by the existing addressed reader. This proof applies to streams. Independently obtain the target bodies and construct the service records from the target inventory.

Record traffic for the actual target calls, including requested and returned stream keys and the sum of request and response body bytes. Exclude transport headers. Calculate avoided packed payload bytes directly from the verified local records. The target does not serve reused payloads during the pilot. Verify the assembled CF or CFE locally against the pinned target inventory and any existing independent local export. Preserve the source cache and confirm that the target revision remains pinned.

## Verification

Exercise both a reused stream and a stream that requires download if the laboratory snapshots offer both. Confirm the object body still comes from the target when its stream is reused. Use the existing packing and hash checks. A locally restored member with a different packed hash must not be treated as a hit.

## Pilot Result

The saved source archive and separately pinned target shared the extension root. The target used revision 6 for its 1,804 bodies and 744 active streams. The pilot read every body from the target and requested the only stream with a differing packed hash. It reused 743 streams, totaling 6,040,031 packed bytes. The reused keys were absent from all addressed request and reply batches.

The 113 addressed calls carried 2,632,746 request bytes and 4,004,188 response bytes. Including the manifest and provenance reads, the target traffic totaled 2,635,933 request bytes and 6,252,518 response bytes. No complete version was requested. The assembled CFE contained 2,548 native records, all matching the existing target Configurator export after decoding. The source archive and core files of the original laboratory repository retained their hashes.
