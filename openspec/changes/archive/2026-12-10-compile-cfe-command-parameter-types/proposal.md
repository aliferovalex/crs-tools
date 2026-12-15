## Why

ibcmd-rs exports a common command parameter type but rejects loading a CFE
XML tree when the type is added or cleared. Native target CFE preparation
already verifies the type and its references.

## What Changes

Reuse the existing compiler for complete type patterns. Give the CFE
compiler a temporary command without a parameter type, then install
the verified compiler-generated pattern and check the whole final XML.
