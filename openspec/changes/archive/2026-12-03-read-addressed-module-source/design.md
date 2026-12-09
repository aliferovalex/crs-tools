## Decisions

Share stream selection and snapshot verification with single-module preparation.
Confirm the current object descriptor and pinned repository version after reading
the BSL. Only the addressed object body and selected external stream are requested.

Return the source inline by default. When an output file is requested, publish
the UTF-8 bytes without a BOM into a new file using the existing atomic
no-replace primitive. Return the same SHA-256 in both modes.
