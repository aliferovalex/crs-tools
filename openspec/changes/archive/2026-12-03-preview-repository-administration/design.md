## Decisions

History reads the version list with labels in one response and skips the embedded
file field. The preview identifies the repository, the first and latest
observed versions, the selected boundary or interval, and the affected records.
Rollback lists existing versions after the boundary. Truncation lists versions
before it. Merge lists the existing records from the first through the last
selected version, inclusive. Use the actual version list even when the numbering
has gaps. These are inspection ranges. The survivor identity and label handling
during native merge are still subject to protocol verification.

Use pagination and a digest over the repository ID, operation, boundaries,
observed endpoints and all affected records. The digest lets readers detect a
change between pages. It is not an approval token.

A release preview reads the selected lock, counts the owner's current sessions,
and rereads the lock. Return the capture timestamp, owner UUID and observed
object version. An absent lock or changed observation yields a specific failure.
The command neither infers permissions from the session count nor exposes the
session bindings. Neither preview calls a mutating RPC.
