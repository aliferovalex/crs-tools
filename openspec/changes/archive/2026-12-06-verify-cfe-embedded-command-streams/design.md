## Design

Resolve the complete command declaration through its owner's metadata profile and read its native UUID, name and module stream key using the existing command and resource readers. Reconcile this inline identity with the parent's feature map. For a new or removed stream, require the matching command declaration and BSL path on the correct side of the change. Use the existing packet and stream verification to keep unrelated versions and validate the graph. Retained references to a removed command UUID prevent preparation.

Start with the canonical catalog command verified by the stock compiler. Extend the same mechanism to other verified native owner profiles using the same evidence for the body, owned stream, full CFE round-trip and repository packet.

A new command's stream key is absent from the source archive, as expected for a new feature identity. Resolve it from the verified target declaration and command collection, prove that the parent exists and the stream key is free in the source, then include it with the parent's packet records. Existing and removed streams use the source archive's owner binding.
