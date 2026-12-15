## Decision

Pin the target revision and the local source generation. For the clone pilot require matching repository UUID, configuration root, platform and active registration. Include the complete original and local tokens in the evidence. Obtain the target's registrations, versions, and collection order from its own inventory.

Plan body and stream reads independently. A change to the owner's body can require fetching its body while leaving every stream in place. Use the registered owner, stream key and stream token for the stream decision. An unchanged stream read during the experiment can be checked in chunks from the transferred frame without allocating another copy of the payload.

Use the existing addressed snapshot reader for an independently selected sample of equal-token entries and for changed or missing bodies and streams. Compare compressed bytes and decoded payloads. Treat any decoded mismatch at an equal token as evidence against automatic reuse. Record encoding-only differences as distinct findings. Include control reads with changed tokens to check discrimination. Report the sample coverage and separate its transfer from the targeted delta.

Construct a read-only composite image using the target inventory, changed and new entries, and explicit removal of source-only entries. Check the target service record inventory, bind downloaded record hashes to the pinned revision and verify that the source is unchanged. Record whether the result was materialized to a standalone CF. Unsampled equal-token entries remain candidates even if the image can be read by the compiler.

## Pilot Result

All 128 sampled bodies and 84 sampled streams matched after decompression. Compressed bytes differed for 52 of those records. A separate, approximately 1.41 GiB vendor stream had the same token and decoded hash but different compressed bytes. It was requested by the initial plan because that plan incorrectly tied stream reuse to the owner's body version. The corrected plan retained the vendor stream and used independently validated responses for 303 bodies and 224 streams. Their packed payload totaled about 8.57 MiB.

The saved composite resolved to the target inventory with 527 replacements and 51 removed entries. A small independent case also produced and reread a standalone CF with a replacement, addition and removal. Available disk space limited the live pilot to a complete logical overlay. The sample supports reuse as an experimental clone assumption. Unsampled revision 5 entries remain candidates.
