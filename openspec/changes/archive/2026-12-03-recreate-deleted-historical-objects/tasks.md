## 1. Prepare recreation from history

- [x] 1.1 Resolve deleted historic UUIDs and the full stored subtrees.
- [x] 1.2 Merge the restored registrations into current owners and publish one verified local packet.
- [x] 1.3 Expose CLI and MCP, document the scope and verify positive and conflicting cases without repository writes.

Lab preflight was ready for a deleted catalog form (22), a constant (25) and
five related objects (98) including two stored forms. A theme color (39) and
an exchange-plan branch (91) also prepared. The action rejected an existing
object, an independently selected child with a deleted parent, and a branch
with an unresolved dependency. Designer 8.5.1.1529 loaded CF files built from
the packets for 22 and 98 in a separate file infobase and matched all 3 and 9
restored files on export. The recreated version 22 native form stream differed
bytewise. No repository write was sent.
