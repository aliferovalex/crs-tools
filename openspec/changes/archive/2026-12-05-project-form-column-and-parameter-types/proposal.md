## Why

A stable metadata rename can leave the former generated type name in a form column or parameter. Whole-form preparation then fails even though the source native form still uses the retained TypeId.

## What Changes

Extend the managed form rename proof to direct columns, additional table columns and named parameters. Use the same effective XML for compiler input and verification in complete, partial and addressed preparation. Preserve explicit edits and native stream versions where the form itself is unchanged.

## Capabilities

- complete-xml-change-planning
- partial-xml-change-planning
- python-local-preparation
