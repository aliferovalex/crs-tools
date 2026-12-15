## Why

A retained adopted register can contain a local managed form. That registration currently forces a whole-CFE bootstrap when preparing inherited inline field changes. The compiler can then reject an unrelated adopted chart even though the register field change is valid.

## What Changes

Build the scoped register declaration without stored child names that are identical in the source and target. Keep the original child registrations, bodies and streams during the native merge and verify the full output.
