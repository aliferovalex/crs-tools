## Why

An earlier regression test expects a sparse checkout to reject a same-name catalog replacement when the dependent subsystem XML is absent from the working directory. The current planner discovers that declaration in the pinned basis. The regression should verify that CRS includes the necessary dependency change and preserves the sparse checkout.

## What Changes

- Cover a catalog UUID replacement with a readable subsystem in the frozen basis only.
- Document when the planner can reuse the frozen declaration for this case.
