## Design

Recognize the canonical `Commands/<name>/Ext/CommandModule.bsl` segment
beneath the independently stored owner's path. Validate the same native
owner chain as for ordinary modules. Use the existing native command reader
to resolve the exact name and stream suffix of a command for supported owner
layouts. Require the UUID to be a feature of that owner and the stream to be
registered. Reject ambiguous names and missing or opaque streams.

Use the shared module group compiler and finalizer with the command's
stream key and the containing object's ID. Exact whole BSL and native
module companion verification still apply. Group all updates of one owner.
