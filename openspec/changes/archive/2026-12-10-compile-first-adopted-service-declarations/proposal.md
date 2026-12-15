## Why

ibcmd-rs requires service properties absent from first-adoption XML. A
native target CFE currently works for first adoption of HTTP and web
services, but someone working from a complete XML tree must provide it.

## What Changes

Reuse verified first-adoption compilation with a matching main CF.
Restore the adopted registration after ibcmd-rs compiles a temporary
service declaration. Reuse the existing module override pipeline.
