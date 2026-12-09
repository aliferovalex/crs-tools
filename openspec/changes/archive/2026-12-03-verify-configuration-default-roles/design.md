## Design

Keep the complete inverse export gate. Independently validate the
Configuration default role list and its legacy scalar in the known native
property layouts. Both current layouts and the retained 68/61 root in the
saved 8.3.27.1936 configuration use the same role fields. Recognize 68/61
through the existing retained root identity check. Resolve the names from
the source and target XML to the Role UUIDs registered on that side. The native list must match the declared
identities; unknown or malformed references fail closed.

The generic reference validator still checks role object UUIDs and the
owner graph. Discount the MDObjectRef type only for verified entries at the
DefaultRoles property. Other occurrences continue through normal protected
UUID checks. Reuse this proof for the complete and stored-lifecycle paths.
