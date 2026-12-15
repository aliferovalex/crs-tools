## Context

The saved Designer witnesses contain identical declarations and service links.
Adding or removing the local schema toggles a controlled property state in the
native body. Both directions currently fail the final CFE export check after
the native donor staging step restores the original body.

## Decisions

Verify the whole exported schema through the existing resource coverage and
match its bytes to the native stream. Bind its addition or removal to the
retained package body, even when the owner declaration XML is unchanged.
Before packing, validate the controlled state against stream presence on both
sides and reuse the whole body comparison after masking that single state.
Carry the unmodified donor bytes and the existing graph relations into the
packet.

## Verification

Exercise both transitions with the adjacent service retained. Check the
affected capture set, native body and stream, removal, namespace and rejection
of unrelated native changes. Reapply the prepared result in Designer.
