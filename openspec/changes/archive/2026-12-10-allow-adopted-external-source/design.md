## Context

CRS already enforces the minimum platform version for own and adopted external
data sources. Designer accepts first adoption. ibcmd-rs 0.9.0 fails to create the
adopted declaration from XML. The current native donor route verifies the full
target XML before handing the result to the common lifecycle gate.

## Decision

Apply the existing root adoption checks to the verified native declaration.
Check the source binding and type identities through the normal packet path.
Use the existing removal and retained-reference checks for the inverse operation.
The compiler remains responsible for creating native bodies from XML.

## Verification

Use independent Designer images before and after the adoption. Verify the root
collection, native owner body, binding, capture scope and packed versions from a
local plan. Compare the inverse removal and reject a retained reference.
