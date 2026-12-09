## Why

A frozen main section interface can reference inline commands by the qualified name of their owner. Renaming that owner also changes these selectors.

## What Changes

Resolve each inline selector in the native source owner and verify that the same command UUID survives in the whole target owner declaration before projecting its final qualified name.
