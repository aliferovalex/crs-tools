## Why

ibcmd-rs checks exported XML against its compiler input. It accepts structural CRLF and LF as equivalent but can reject an otherwise valid managed form when the whitespace between two elements differs from its export. This prevents preparation even when the edited values are supported.

## What Changes

Reuse the element-only indentation staging already used for metadata declarations. Apply it to the temporary managed form input while retaining the existing native compiler and whole-file verification.
