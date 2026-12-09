## Why

Changing an object's name changes the qualified paths of its descendants,
even when their declarations, bodies and external streams stay identical.
Addressed preparation currently requires those descendants to be exported
and submitted at their new paths.

## What Changes

- Allow an unedited descendant branch to follow the rename using verified
  native bodies and descriptors.
- Reuse the retained-collection proof and carry over stream versions.
- Keep compiling explicitly submitted changes and enforce the existing
  identity, graph and whole-file checks.
