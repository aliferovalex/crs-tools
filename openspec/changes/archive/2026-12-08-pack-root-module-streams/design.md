## Context

An independent file-base export on 8.3.27.2342 produced four root modules. All four raw DEFLATE records matched the existing standalone module profile and differed from default packing. Their names use the UUID of the General feature.

## Decisions

- Read the General feature UUID from the verified root content. Confirm that the repository header declares the feature. Resolve the module slots from the same route registry as for standalone objects.
- Restrict the root lookup to writes whose feature and suffix can identify a module. Retained streams, removals and unrelated resources need no root module classification.
- Use the existing native packer for every matched slot. The header and externals continue to derive the stream version from the bytes written.

## Verification

Compare packed bytes with the independent native CF and exercise addressed root preparation together with the existing module group and XML basis regressions. Cover a matching suffix on a different contained feature to establish that suffix alone cannot select the profile.
