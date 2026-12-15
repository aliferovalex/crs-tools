## Context

A pair of synthetic references exchanged names. The first imported schema 1 and the second schema 2. When the first adopted schema 2 under its new name, its path was the second owner's former path. The stream inventory included it but the submitted files did not. The integrity check correctly refused the mismatch.

## Goals / Non-Goals

Preserve the proof and replay checks. Do not recover ownership from equal bytes. Avoid metadata-class-specific rules. No unsupported extension capability is inferred.

## Decisions

Reuse the existing unique whole-resource companion binding as evidence of target ownership. Invert verified moves in one hop. A submitted path vacated without an incoming move is an addition, even if its previous occupant has identical bytes. Select changed files by target path so an added member cannot trigger a write to its former owner. Verify both the packet and the promoted local snapshot.

## Risks / Trade-offs

An obsolete file may still exist in a working copy. A target path needs a verified binding, and the complete bundle must pass compiler and reverse export checks. Arbitrary obsolete edits must still fail.
