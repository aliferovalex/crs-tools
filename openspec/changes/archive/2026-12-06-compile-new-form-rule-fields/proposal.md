## Why

The shared conditional appearance editor can reuse existing form attributes.
A whole form edit can also introduce the fields it uses. The stock compiler
writes the declarations independently, but rejects the combined layout and
rule or loses its native bindings.

## What Changes

- Compile the changed layout with the rules projected out, then resolve the
  added fields from the candidate's native declarations.
- Use the same layout finishing step for CF and CFE.
- Verify native bindings and the complete exported form before packaging.
