## Context

Designer applies an adopted external source with a table, field and local form.
ibcmd-rs 0.9.0 rejects the adopted table during export, including when its CFE
is supplied as the native donor. Suppressing the unrecognized states on a
temporary copy exports a table, but loses the properties controlled by those
states. The full XML comparison is required before preparing a packet.

## Decision

Include messages of failed and refused opaque entries in the existing bounded
exception message. Keep the aggregate reason and the structured report that the
recovery logic checks, and use the same validated storage entries for failure
messages and disk space detection.

## Verification

Reproduce the error from a synthetic Designer CFE. Verify a report with failed,
opaque and supported entries and check the preparation response using the real
compiler on both CLI and MCP paths.

## Compiler reproduction

Run `ibcmd-rs cf export` on the synthetic CFE `cfe_adopted_external_table_851.cfe`
using `--platform 8.5.1.1529 --index`. The `failed` entry for the adopted
table first reports property UUID `e17188af-805e-4eb5-8a77-b5b296a79007`.
Designer applied both the sample and a separate CFE with a local managed form.
