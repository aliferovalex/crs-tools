## Context

The same rejection was reproduced changing a web service comment, its
module, a root comment and an existing local schema. Projecting the retained
XDTO body for the compiler removes that mismatch and yields only the
intended record changes. The compiler already uses the same temporary
representation to export an adopted XDTO declaration.

## Decisions

Reuse the compile and restore stage already used for retained common
attribute properties. For a retained XDTO, verify the declaration, native
namespace, adoption UUID and schema state before projecting the source.
Require the compiled projected body to match and restore the original
packed body. Reuse complete reverse export and its resource binding to
verify the result.

The new retry applies when the desired declaration and presence of the
schema stay the same. Addition or removal of the local schema remains
available through a verified native CFE because it also changes the
controlled state.

Designer checks the controlled schema against the main configuration. A
schema synchronization is valid when the main configuration carries the
matching schema. The local package verification checks the bytes and retained
metadata of the extension itself.
