## Why

An addressed preparation can retire a standalone BSL stream or a supported
configuration root resource. A single removal manifest containing both
currently fails root path validation. Related edits need one repository
version and one review.

## What Changes

- Route each path in the versioned removal manifest to its existing ownership verifier.
- Combine the verified root and object stream changes in the addressed lifecycle.
- Support an exported or opaque root and retain whole-file compilation and inverse verification when XML is submitted.

## Capabilities

- Modify `python-local-preparation` with mixed addressed root resource and module removal.
