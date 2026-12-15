## Context

The lifecycle already validates adopted roots and stored children separately,
using the class's native collection profile. A second owner list gates
branches whose adopted parents are first created or removed in the same
package. That list was also used to select reference and property state
normalizers before the verified target is ready.

## Decisions

Apply the established root adoption and child collection checks to the branch
as a whole. Preserve the binding, whole branch removal, native stream, and
graph checks. Select preparation-time normalizers by the layout each one
knows how to verify.

## Verification

Use the already verified managed form witnesses for all four register kinds.
Prepare and plan the branch both ways, checking child and feature groups,
incoming dependencies, exact native body and streams, and capture scope.
