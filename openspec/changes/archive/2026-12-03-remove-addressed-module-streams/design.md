## Design

Use the existing `Configuration.Resources.json` schema with canonical
paths and exact stream versions. A non-root module path selects the
addressed module group. Existing root-only resource operations keep their
current behavior. Resolve each requested module through the same verified
native owner and slot as a whole-file BSL edit.

Check the precise stream version before reading its content. A competing
file, absent stream, or embedded form slot blocks the group. Record the
deleted path and pinned stream in the review. Read original BSL when it is
available for the diff. Use the existing explicit stream-removal delta, keep
the owner's body and other registered versions, and assemble one packet.
