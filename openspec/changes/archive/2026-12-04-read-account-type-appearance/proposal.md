## Why

The saved KA form has three conditional appearance rules that compare one bound field to accounting account types. The stock exporter rejects the form even though its binding and all three values can be verified.

## What Changes

- Accept witnessed AccountType equality predicates using the original field binding.
- Verify the original typed values in the isolated KA form export.
