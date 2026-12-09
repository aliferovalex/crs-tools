## Why

Addressed preparation can reject a valid existing catalog whose declaration
contains a default value referencing a predefined item. Reading the referenced
owner body alone is insufficient to reverse export this declaration.

## What Changes

Load the pinned predefined stream when a source declaration names a
nonempty typed reference to a predefined item. Keep the stream as compiler
context and verify the submitted files and final graph as usual.
