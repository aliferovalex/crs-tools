## Context

The same swap produced two stream writes on a complete XML tree and none on a partial baseline. The compiler normalized line endings in the definition. The source stream and complete owned exports are available before final CF verification.

## Goals / Non-Goals

Distinguish movement from a content change using the prior owner and complete stream membership. Avoid field serialization. Do not retain structured streams using file equality alone.

## Decisions

Classify added and dropped paths within the UUID's own set. Match stable stream keys and resource routes. Require a complete one-to-one mapping of primary and companion files, verified source bindings, semantic XML equivalence and exact opaque payloads. Share the existing compound preservation rule. Restore original versions as well as payloads and keep final reverse export mandatory. The same identity principle applies to CFE, but its storage and validation are separate.

## Risks / Trade-offs

An added member, missing member, changed byte, independent donor or structured reference invalidates simple retention. A previous occupant's file must not establish equivalence. Test a pure swap and a mixed change through the stock compiler and local baseline advancement.
