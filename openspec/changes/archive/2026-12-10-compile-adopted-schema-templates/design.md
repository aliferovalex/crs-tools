## Approach

Reuse the template compiler and declaration closure. The original source schema must compile against the pinned source root and source declarations. In a combined edit, compile the other changes in the projected extension first, preserving the projected template declarations. Omit an edited schema stream from that temporary projection so a reference to a removed source provider cannot prevent compilation. Compile the target schema against the candidate root and the corresponding target declarations. This makes a new provider available before the resource is compiled.

Compare the complete native source schema against its inverse compilation. Verify the assembled CFE by complete reverse export and normal package preparation, including dependency additions and removals. A missing provider registration, unverified native dependency or different exported resource disproves safe reuse.
