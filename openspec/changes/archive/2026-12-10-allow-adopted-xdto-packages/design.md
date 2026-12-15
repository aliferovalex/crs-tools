## Context

Designer accepts a native adopted XDTO declaration with a controlled namespace
and either an inherited schema or an explicit controlled schema stream. The
native service relation targets the local adoption's UUID in both cases.

## Decisions

Use the existing reverse export projection. Clear only the measured controlled
markers from a temporary copy and restore the namespace from a validated native
declaration slot. Verify the complete desired XML and resource set, then carry
the original body and schema bytes into the packet. Refuse unverified states
and an incomplete or inconsistent schema stream.

The common lifecycle checks verify the adoption, native registration and
service dependency. Own packages still require their schema stream. Preparation
of newly adopted bodies uses a native target because ibcmd-rs 0.9.0 rejects the
namespace when compiling the adopted XML.

## Verification

Use independent Designer targets with and without a local schema and with a
local service using the adopted type. Check native bodies and streams, relation
edges, capture scope, inverse removal and a target with a mismatched namespace.
