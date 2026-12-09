## Evidence and scope

The historical common-module stream on 8.3.27.1936 was reproduced byte for byte with raw DEFLATE at level 6 and memory level 9. The preceding CRS stream was reproduced with memory level 8. Their decoded bodies were identical. A synthetic main-configuration dump on 8.3.27.2342 independently reproduced the Designer streams for a common module and both report modules with memory level 9.

The working hypothesis is that 8.3.27 uses this compression profile for standalone module streams. It would be falsified by a Designer-produced standalone module stream on 8.3.27 with a decoded payload that cannot reproduce its compressed bytes using the profile. A managed form has a separate whole-form stream and has no supporting evidence from these observations.

## Decision

Select the profile by the requested platform series, the source metadata revision and the already verified standalone module route. Pass the resulting packed payload to the existing native stream updater, which verifies that it decodes to the compiler result and calculates the SHA-1 used in metadata and externals. Body packing, revision 5, form editing and full-CFE streams retain their existing handling.
