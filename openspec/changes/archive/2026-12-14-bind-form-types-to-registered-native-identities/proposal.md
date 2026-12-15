## Why

A managed form may use an existing generated reference type while the corresponding owner XML is unavailable. A local CF control showed that the registered catalog body's reference type UUID equals its generated XML TypeId. Staging that TypeId produced the same form body and stream as the readable control. Current reconciliation rejects the missing type declaration.

## What Changes

- Resolve supported generated types of stationary registered owners directly from native layout evidence.
- Stage temporary type IDs for local addressed and partial form compilation, preserving readable submitted XML.
- Verify strong dependencies and their removal independently of button and panel selectors.

## Impact

Local managed form preparation for CF. No repository write. Retain the CFE type index contract, typed paths, independent feature proof and ordinary XML compilation when available.
