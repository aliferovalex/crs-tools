## Why

Configurator accepts local synonym and comment edits to a retained adopted template. ibcmd-rs rejects the same edited declaration after reverse export. This also prevents changing the declaration and its resource in one package.

## What Changes

- Compile the common properties in a temporary own declaration and transfer the verified compiled values to the retained adopted record.
- Keep using whole-resource compilation for edits to a template resource, preserving its packed bytes when only the declaration changes.
