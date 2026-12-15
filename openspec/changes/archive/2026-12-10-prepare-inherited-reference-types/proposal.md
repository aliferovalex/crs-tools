## Why

ibcmd-rs 0.9.0 cannot export a scoped main declaration with an inline type that refers to a provider outside the compiler scope. A newly adopted inline field must retain the native type from the main configuration even when its complete CFE declaration omits Type.

## What Changes

Project inherited reference alternatives out of the temporary compiler view. Verify all remaining native data and restore the whole inherited type pattern without resolving its UUID against CFE declarations.
