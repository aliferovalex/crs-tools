## Design

For rollback, the first version is retained and the selected version becomes the latest. For truncation, the selected version becomes the first and the latest is retained. State the expected number of remaining records. Selecting the existing last or first version respectively is a no-op. For merge, describe the selected records being consolidated into one and the expected record count. Preserve an observed endpoint if it is outside the selection. Use null for an affected endpoint because merge version identities, numbers and label handling require further native evidence.

The history observation digest covers all version records read in that observation, including comments and labels, and is stable across pagination. Its payload is versioned across the format change. A lock observation digest covers the depot identity, the stable capture tuple and the owner's observed active session count. These digest fields identify read-only snapshots and confer no approval to modify a repository.

Platform behavior reference: [1C Developer Guide, 34.3.11](https://1c-dn.com/download-trial/files/guides/developer_guide.pdf#page=1800).
