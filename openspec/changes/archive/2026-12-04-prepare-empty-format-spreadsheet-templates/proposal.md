## Why

The KA development repository contains a valid spreadsheet template without format definitions. ibcmd-rs compiles whole XML for this template but rejects the reverse export, so CRS cannot currently prepare changes to it.

## What Changes

- Recover whole XML for the witnessed empty-format spreadsheet layout.
- Use the recovered XML in addressed reads and in the complete validation of prepared packets.
- Keep the compiler-generated empty format table and all unrelated native records in the final packet.

## Capabilities

### Modified Capabilities

- `python-repository-xml-reads`: Recover a verified empty-format spreadsheet template.
- `python-local-preparation`: Enable whole-file spreadsheet changes with an empty format table.
