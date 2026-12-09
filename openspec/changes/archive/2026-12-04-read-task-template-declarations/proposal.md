## Why

The ibcmd-rs 0.7.0 Task reader rejects a nonempty first child collection. For a Task this is the stored Template collection. A saved KA task and its independently readable text template reproduce the problem.

## What Changes

Recover whole Task XML with stored template registrations on indexed and addressed reads. Preserve native versions, collection order and template files. Exercise normal local preparation of Task and its stored templates.

## Capabilities

- Modify `python-repository-xml-reads`.
- Modify `python-local-preparation`.
