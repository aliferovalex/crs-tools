## Why

Historical restore rejects an existing object that was renamed, even when
its UUID, class and ownership are unchanged. Addressed preparation already
understands native root registration, nested registration renames and
descriptor-only updates for untouched descendants.

## What Changes

- Add an explicit option to restore historical names together with the whole
  selected files through the existing history restore commands.
- Bind the same UUIDs at their historical name paths using verified current
  registrations.
- Include only required owner registration and untouched descendant descriptor
  changes outside the selected historical content.
