# python-repository-history Specification

## Purpose

Expose committed versions, labels, object changes and historical CF snapshots through the shared Python CLI and MCP.

## Requirements

### Requirement: Read repository history through CLI and MCP

The CLI and MCP SHALL expose read-only paged queries for versions, labels, object history and comparison of two committed version numbers using the same profile and the Python repository transport. Version rows SHALL expose metadata and omit native file payloads.

#### Scenario: Filter by author, dates and label

- **WHEN** the caller requests versions within two calendar dates for an author and a label
- **THEN** the result includes only matching versions in descending version order, and both date boundaries are inclusive

#### Scenario: List labels

- **WHEN** the caller requests labels with a version or label name
- **THEN** the result lists matching labels with their version numbers

#### Scenario: Find changes for an object

- **WHEN** the caller supplies an object UUID and optional version bounds
- **THEN** the result lists changes for that UUID in descending repository version order, including deletion records

#### Scenario: Compare two versions

- **WHEN** the caller supplies two existing version numbers
- **THEN** the result lists added, removed and modified object descriptions at the endpoints in the requested direction
- **AND** objects absent at both endpoints are excluded
- **AND** the comparison does not request bodies, streams or full configuration snapshots

### Requirement: Export a historical repository version to CF

The CLI and MCP SHALL save a repository version identified by a committed version number to a new local CF file through the file-backed native transport. They SHALL verify the selected number and UUID against the server response and verify the archive configuration root before publishing the CF. The operation SHALL leave the repository unchanged.

#### Scenario: Export a prior version

- **WHEN** a caller supplies a known version number and the path of a new CF file
- **THEN** the resulting configuration contains the bodies and streams from the requested version and the output reports its path and SHA-256

#### Scenario: Different version or existing destination

- **WHEN** the server returns a different version or the local destination already exists
- **THEN** the command fails without overwriting an existing file or publishing an unverified CF

### Requirement: Set a label on an existing repository version

The CLI and MCP SHALL prepare a read-only label plan for a concrete existing version. The plan SHALL include the target profile, repository identity, account, version number and UUID, comment of that version, and before and after labels. An apply request SHALL require explicit execution and the SHA-256 of that same plan. The MCP SHALL only expose apply when repository configuration writes are enabled.

#### Scenario: Approve an available version

- **WHEN** a caller applies the exact approved plan for a version without a label
- **THEN** CRS issues a single create-label request for the approved version and checks the version identity and label by reading it back

#### Scenario: Replace an existing label

- **WHEN** a caller explicitly requests replacement and applies the plan for the one existing label
- **THEN** CRS issues a single label write for that version and verifies the replacement by reading it back

#### Scenario: A different label or version appears

- **WHEN** the version identity or reviewed metadata has changed, or creation is requested on a version with a different label
- **THEN** CRS rejects the request before issuing a write

#### Scenario: The exact label already exists

- **WHEN** the approved version already has the desired label and comment
- **THEN** CRS reports that label without sending a write

#### Scenario: Write outcome cannot be verified

- **WHEN** the response to a create-label request is lost or the read-back cannot confirm the approved label
- **THEN** CRS reports an unknown outcome and performs no automatic retry

### Requirement: Prepare restoring an existing module from history

The CLI and MCP SHALL prepare a local module change from a historical repository version for an existing object UUID and a supported standalone Module route. They SHALL resolve the object descriptor as of the selected version and read its selected stream. The preparation SHALL use the normal module compiler, preserve the current object body and other streams, and provide a diff plus the selected repository version number and UUID and source BSL SHA-256.

#### Scenario: Restore historical text

- **WHEN** a caller supplies a committed version in which an existing object's module was readable
- **THEN** the local packet contains the historical BSL text using the current object descriptor as its basis
- **AND** applying that packet still requires a separate approved commit plan

#### Scenario: Module unavailable or identical

- **WHEN** the historical source or current module is unavailable
- **THEN** no packet is published
- **AND WHEN** the historical text matches the current text
- **THEN** the diff is empty and no packet is produced

#### Scenario: Preparation does not write to the repository

- **WHEN** the tool prepares a restore or rejects an input
- **THEN** it sends no capture, commit or history mutation requests

### Requirement: Compare the historical contents of one object

The CLI and MCP SHALL compare an object UUID at two committed repository versions in the requested direction using addressed snapshots. The operation SHALL omit full payloads and SHALL NOT request a full configuration.

#### Scenario: Compare unchanged state or absent object

- **WHEN** the object descriptor is identical at both endpoints or the object is absent at both endpoints
- **THEN** the result has no changes and no snapshot reads are issued
- **AND** the response distinguishes absent endpoints from present endpoints

#### Scenario: Compare different states

- **WHEN** the object exists at one or both endpoints and the state differs
- **THEN** the result reports added, removed or modified content in the requested order
- **AND** the result identifies both committed versions by number and UUID

#### Scenario: Choose the representation

- **WHEN** the caller requests XML mode
- **THEN** the result shows changed files, available text diffs and changed XML values
- **AND WHEN** the caller requests native mode
- **THEN** the result shows changed body and stream names, hashes, sizes and available text diffs without a compiler

#### Scenario: XML representation unavailable

- **WHEN** historical content exists but the compiler cannot export the selected object's XML
- **THEN** the result reports unavailability instead of claiming there are no changes

#### Scenario: No writes

- **WHEN** the caller compares historical content
- **THEN** CRS issues no capture, commit or history mutation requests

### Requirement: Prepare restoring an existing object from history

This default mode applies when `restore_names` and `restore_children` are false or omitted.

The CLI and MCP SHALL prepare a local addressed restore using the verified XML/BSL export of a single existing object at a selected committed version. The review SHALL identify the source version and files. Any later placement SHALL use a separate approved commit plan.

#### Scenario: Restore XML and associated files

- **WHEN** the current and historical object have the same location and stored children, and their whole owned file exports can be verified
- **THEN** the compiler receives the whole historical files owned by the selected object
- **AND** preparation returns a diff against the current object and a packet that changes only that object's contents, including verified file additions and removals

#### Scenario: No difference

- **WHEN** the historical files match the current files
- **THEN** the local diff is empty and no packet is published

#### Scenario: Unsupported or unsafe restore

- **WHEN** the object is absent, its readable export cannot be verified, the historical location differs, a file inventory change cannot be proven, or the compiler requires a change to another object
- **THEN** preparation fails without publishing a packet

#### Scenario: Repository unchanged during preparation

- **WHEN** the operation prepares or rejects a restore
- **THEN** it sends no capture, commit or history mutation requests

### Requirement: Delete a label from an existing version

The existing label plan and apply commands SHALL accept an explicit delete operation with the exact current label name. The plan SHALL show the full existing label with an empty after state. Apply SHALL require the hash of the current reviewed plan and explicit execution.

#### Scenario: Approve label deletion

- **WHEN** the current version and label match the approved plan
- **THEN** CRS sends one native removal request for the approved version number
- **AND** CRS verifies that the same version exists without the label

#### Scenario: Missing, changed or unexpected label

- **WHEN** the version does not have one matching label or the approved state has changed
- **THEN** CRS rejects the request before issuing a write

#### Scenario: Cannot verify outcome

- **WHEN** the request fails or read-back cannot confirm the approved outcome
- **THEN** CRS reports an unknown outcome and performs no automatic retry

### Requirement: Prepare restoring an explicit object selection from history

This default mode applies when `restore_names` and `restore_children` are false or omitted.

The CLI and MCP SHALL prepare whole verified historical files for a selection of
at least two distinct object UUIDs from one committed version against a single
current repository head. The operation SHALL preserve each selected object's
identity and stored child membership and restore the historical file inventory.
Any placement SHALL use a separate approved commit plan.

#### Scenario: Compile related historical changes together

- **WHEN** a caller selects existing objects whose historical files are compatible together
- **THEN** CRS compiles their combined files and produces one local diff and at most one packet
- **AND** the review identifies the historical version number and UUID and every selected object's historical version and file hashes
- **AND** added and removed owned file paths are reported and verified against the resulting target
- **AND** the packet only changes selected objects with differences

#### Scenario: Reject an incompatible or stale selection

- **WHEN** an object is missing at an endpoint, its identity or stored children cannot be preserved, a file inventory change cannot be proven, its export is unavailable, the repository head moves, or compilation requires a change outside the selection
- **THEN** CRS reports a conflict without publishing a packet

#### Scenario: Already restored

- **WHEN** all selected files already match their current state
- **THEN** CRS returns an empty diff without a packet

#### Scenario: Prepare only

- **WHEN** CRS prepares or rejects the selection
- **THEN** it sends no capture, commit or history mutation requests

### Requirement: Prepare recreation of deleted historical objects

The CLI and MCP SHALL prepare a local packet recreating one or more deleted
metadata objects and their stored descendants from a selected committed version.
CRS SHALL preserve their original UUIDs and file contents, and add the required
registrations to the current declarations of surviving owners.

#### Scenario: Restore a deleted branch

- **WHEN** a selected object and its stored descendants existed at the chosen version, are now deleted, and their surviving owner accepts their original registrations
- **THEN** the packet creates exactly those verified UUIDs and changes only the surviving registration owners
- **AND** the review identifies the historical version, selected and restored UUIDs, owner registrations and complete file differences

#### Scenario: Combine related objects

- **WHEN** a caller selects related deleted branches whose historical whole files need each other
- **THEN** CRS compiles them in one addressed preparation and includes them in one packet

#### Scenario: Reject changed or incomplete state

- **WHEN** a selected UUID lacks a valid historical state or deletion, a required owner or reference is unavailable, an owned export is incomplete, a registration collides, the pinned state changes or the package would alter other objects
- **THEN** CRS fails without publishing a packet

#### Scenario: Separate placement

- **WHEN** CRS prepares or rejects the historical recreation
- **THEN** it issues no capture, commit or history mutation requests
- **AND** applying a prepared packet requires the ordinary independently approved commit plan

### Requirement: Recreate root members using verified native registrations

Historical recreation SHALL prepare registrations for top-level objects from
the current native root snapshot. It SHALL preserve the current root settings
and shall not require its current Configuration.xml.

#### Scenario: Recreate deleted root members

- **WHEN** a caller selects deleted top-level objects with complete historic
  files and supported native root collection slots
- **THEN** the local packet adds their UUIDs to the pinned current collections
- **AND** the review identifies the generated root registration plan with the
  historical source files

### Requirement: Return historical names of selected existing objects

The CLI and MCP SHALL accept an explicit name-restoration option for the
existing object restore actions. The option SHALL preserve all selected UUIDs
and their owners and use the whole chosen historic files.

#### Scenario: Restore a former name and the object's content

- **WHEN** a caller selects an existing object whose historical local name
  differs, its class and owner match, and its historical and current owned files can be verified
- **THEN** CRS prepares the rename and content in the same local packet, including verified file additions and removals
- **AND** an unselected surviving parent receives only the corresponding
  registration edit, while untouched descendants can carry verified
  qualified descriptor updates
- **AND** a top-level name change can use the native root registration plan

#### Scenario: Refuse unsafe restoration

- **WHEN** the current registration, source or target files cannot be
  verified, the new name is occupied, or another object's content must change
- **THEN** preparation fails without publishing a packet

#### Scenario: Prepare locally

- **WHEN** the operation prepares or rejects the restore
- **THEN** it sends no capture, commit or history mutation requests

### Requirement: Restore the absence of a whole optional resource

Object restoration SHALL remove a whole optional resource when the pinned
current and historical native descriptors and complete exports prove its
presence and absence, respectively, and the addressed resource route
supports removal. It SHALL preserve ordinary nonhistorical omission behavior.

#### Scenario: An optional resource was added after the historical version

- **WHEN** an existing selected object has a removable native stream absent
  at its historical endpoint and all its current files must disappear
- **THEN** the packet removes the stream from its original native owner
- **AND** the diff and review name the verified stream and each removed file
- **AND** unrelated streams retain their native versions and payloads

#### Scenario: Unproven or conflicting removal

- **WHEN** the current version, native ownership, complete resource file
  inventory or absence from the historical target cannot be confirmed
- **THEN** the restoration does not publish an unproven packet

#### Scenario: Prepare locally

- **WHEN** CRS prepares or rejects the historical removal
- **THEN** it sends no capture, commit or history mutation requests

### Requirement: Retain a verified unexportable historical resource

Historical restoration SHALL allow an unchanged native stream to be kept
when the compiler identifies it as unexportable by exact native key and
the two pinned snapshots prove the same version, native contents, owner
body and known non-structured ownership route. The remaining selected
files SHALL pass normal whole-file compiler verification.

#### Scenario: Another resource changes

- **WHEN** a selected object contains such a verified unchanged stream
  and the caller restores other supported files or resources
- **THEN** the packet preserves the unchanged stream at the same native version
- **AND** the review identifies the retained stream and SHA-256 of its payload
- **AND** the native owner body is unchanged

#### Scenario: Native equality or ownership cannot be proven

- **WHEN** a reported stream differs or its version, payload, owner body or
  supported ownership route cannot be proven to agree
- **THEN** preparation only proceeds if ordinary verified export succeeds
- **AND** it publishes no packet with unverified changes

#### Scenario: Inspect locally

- **WHEN** the historical preparation resolves or rejects a stream
- **THEN** it sends no capture, commit or history mutation requests

### Requirement: Verify ambiguous historical resource exports by inverse compilation

Historical restoration SHALL accept a supported resource discovery diagnostic
only after a scoped export candidate is independently compiled in the
respective pinned endpoint context and proves the full original native values.

#### Scenario: Restore a changed resource with a verified inverse

- **WHEN** ibcmd-rs reports an exact stream discovery warning and the scoped
  candidate can be verified against the historical and current state
- **THEN** CRS prepares the whole historical resource as an addressed change
- **AND** the compiler context is derived from each respective pinned endpoint
- **AND** other verified files can be included in the same packet

#### Scenario: Reject a lossy or unproven candidate

- **WHEN** a required declaration or resource is unavailable, the inverse
  fails, or the compiled values differ from the original native values
- **THEN** CRS publishes no packet containing the unproven resource
- **AND** existing exact-unchanged retention remains available only when its
  independent native checks pass

#### Scenario: Prepare locally

- **WHEN** CRS verifies or rejects the candidate
- **THEN** it sends no capture, commit or history mutation requests

### Requirement: Restore a historical stored subtree

The existing object restoration actions SHALL accept an explicit
`restore_children` option. When enabled, they SHALL prepare one local packet
for the whole historical stored subtree of each selected surviving root.

#### Scenario: Mixed historical restoration

- **WHEN** a selected root has later descendants, deleted historical
  descendants or changed surviving descendants
- **THEN** CRS restores the historical whole files, UUIDs and native collection order
- **AND** the review identifies the created and removed UUIDs and the exact changed collections
- **AND** the packet can combine restoration of names, when explicitly requested

#### Scenario: Reject scope or compatibility conflicts

- **WHEN** a root or a surviving descendant has changed parent or class,
  a historical-only UUID is active elsewhere, or a current-only UUID existed
  outside the selected historical branch
- **THEN** CRS rejects the preparation before publishing a packet
- **AND** existing checks for missing files, references and unverifiable native order still apply

#### Scenario: Prepare only

- **WHEN** subtree restoration prepares or rejects the changes
- **THEN** CRS issues no capture, commit or history mutation requests
- **AND** applying a prepared packet requires a separate approved commit plan

### Requirement: Restore a configuration subtree from its root

With `restore_children` enabled, the existing restoration actions SHALL
accept a surviving configuration root. CRS SHALL use the complete verified
root files and required historical descendant files in one local packet with
the current configuration root as its anchor.

#### Scenario: Restore root settings and stored membership together

- **WHEN** the current and historical roots have the same verified UUID and
  the required root and descendant files can be verified
- **THEN** CRS prepares the historical root contents and descendant changes together
- **AND** the packet proves the historical top-level UUIDs and native order
- **AND** the review identifies the current and historical collection states

#### Scenario: Reject an incomplete root restore

- **WHEN** root identity, collection membership, files or the resulting
  packet cannot be verified
- **THEN** CRS prepares no incomplete packet

#### Scenario: Preserve an unchanged stored branch

- **WHEN** a descendant and its subtree have identical descriptions and native
  registrations at both endpoints, and no selected object is renamed
- **THEN** CRS can retain the current native objects without exporting their
  historical files
- **AND** preparation still validates any dependencies required to compile the changes

#### Scenario: Prepare locally

- **WHEN** CRS prepares or rejects the root restoration
- **THEN** it sends no capture, commit or history mutation requests

### Requirement: Preserve named predefined identities during historical restoration

Historical restoration of whole declarations with named predefined values
SHALL verify the referenced item's identity from the historical snapshot
against the expected final owner and its predefined resource.

#### Scenario: An unchanged qualified name resolves to a different item

- **WHEN** a selected historical declaration references a predefined item
  and that name resolves to a different UUID at the pinned current head
- **THEN** restoring the declaration alone fails with a conflict
- **AND** no packet is published even if the historical and current selectors are identical

#### Scenario: Restore the declaration and its provider together

- **WHEN** the selection includes files that restore the historical predefined item
- **THEN** CRS accepts the restored reference when the whole compiled files and
  native graph also verify
- **AND** the declaration and item are restored through a single local packet

### Requirement: Preserve predefined identities in historical managed forms

Historical restoration SHALL verify the native owner and item identities
of predefined values in whole managed Form.xml files with each endpoint's
verified repository context.

#### Scenario: An existing selector now refers to a different UUID

- **WHEN** a managed form contains a predefined choice value whose qualified
  name has been reused for a different item UUID
- **THEN** restoring the form alone reports a conflict without a packet
- **AND** a joint restoration with the historical value provider can produce
  a single verified packet

#### Scenario: Preserve literal UUID text

- **WHEN** a choice parameter contains both a typed predefined value and a
  string containing a UUID
- **THEN** identity checks apply to the typed value
- **AND** the submitted literal remains unchanged in the compiled form

### Requirement: Preserve predefined route addressing during historical restoration

Historical restoration of a business-process route SHALL verify predefined
addressing identities in its whole Flowchart.xml from the pinned snapshots.

#### Scenario: An addressing name now refers to a different item

- **WHEN** a selected historical route uses a predefined addressing value
  whose qualified name has been reused for a different UUID
- **THEN** preparation refuses to publish a packet for the route alone
- **AND** a joint restoration with the referenced owner can restore the
  historical addressing value after whole-file and native graph verification

### Requirement: Inspect history affected by maintenance

The Python CLI and MCP SHALL provide a read-only preview of the committed version records involved in rollback, truncation and merge. The preview SHALL include the repository UUID, observed history endpoints, the selected boundary or interval, pagination, a digest of the complete history observation common to all its pages, and the expected effect supported by the documented operation.

#### Scenario: Inspect rollback or truncation

- **WHEN** a caller selects an existing boundary version
- **THEN** the preview returns the existing versions after it for rollback or before it for truncation
- **AND** it shows their observed UUIDs and current labels without requesting a CF
- **AND** it reports the expected first and latest version identities and the expected remaining record count
- **AND** it reports a no-op when the affected range is empty

#### Scenario: Inspect merge

- **WHEN** a caller selects two distinct existing versions in ascending order
- **THEN** the preview includes the existing records between those versions, including both endpoints
- **AND** it reports consolidation into one version and the expected remaining record count
- **AND** it only identifies an expected history endpoint if that endpoint is outside the selected range
- **AND** it does not predict which version identity or labels will survive a native merge

#### Scenario: History changes between pages

- **WHEN** any observed version record or its labels change between two pages
- **THEN** the second page has a different observation digest

#### Scenario: Reject invalid or ambiguous inputs

- **WHEN** a boundary is missing or the server returns ambiguous version or label identities
- **THEN** the preview fails without a repository write

### Requirement: Filter the repository version list by object and configuration release

The version query in CLI and MCP SHALL accept an exact configuration release string, inclusive repository version bounds, and an optional object UUID. These filters SHALL compose with the existing version filters and apply before pagination. The query SHALL remain read-only and shall not fetch object bodies or streams.

#### Scenario: Filter by release and object

- **WHEN** a caller supplies a release, version bounds and an object UUID
- **THEN** the query lists the versions with that release within the bounds where that UUID has a change record, including deletions
- **AND** pagination and the total reflect the complete filtered result

#### Scenario: Find versions with the empty configuration release

- **WHEN** a caller supplies an empty release string
- **THEN** only records with an empty release match

#### Scenario: Candidate history changes during an object scan

- **WHEN** the candidate version headers change between the start and end of an object scan
- **THEN** the query returns a history conflict without publishing a partial page

### Requirement: Compare the content of a page of changed objects

The CLI and MCP SHALL accept an optional `content` mode for comparing two versions. XML mode SHALL provide addressed XML and BSL changes where supported. Native mode SHALL provide native stream changes. Content and required context SHALL be fetched for the selected page only. The default comparison SHALL continue to return descriptions without fetching content.

#### Scenario: Compare a page of changes in reverse order

- **WHEN** a caller supplies two committed versions, `content`, and pagination
- **THEN** the result identifies the version UUIDs and returns addressed comparisons for the selected page in the requested direction
- **AND** an unavailable XML representation is marked on its object without removing other changed objects from the page

#### Scenario: A version is replaced during comparison

- **WHEN** a historical version identity within the range used for the comparison changes during reading
- **THEN** the comparison reports a history conflict without returning mixed snapshots

### Requirement: Verify committed identities for historical reads

Object history and both version and single-object comparisons SHALL confirm the version UUIDs used by the read against committed history before returning the result. CLI and MCP SHALL identify the versions in their successful results by number and UUID.

#### Scenario: An observed version is replaced or removed

- **WHEN** a version within the observed read range changes identity while the operation reads historical descriptions or content
- **THEN** the operation returns `history_changed` without publishing a partial or mixed result

#### Scenario: A later version is appended

- **WHEN** a commit adds a version above the observed upper bound
- **THEN** the operation returns the requested history or comparison for the original range

### Requirement: Shared version selector and exact object history

History queries and commit checks SHALL build equivalent version selectors through a shared filter. Object filtering SHALL retain exact membership, total count and consistency checks before pagination.

#### Scenario: Query a version or the full history

- **WHEN** either caller selects all versions or one number, with or without the labels-only option
- **THEN** both emit the same XML selector with labels enabled and recursion disabled

#### Scenario: A server cannot guarantee exact object membership

- **WHEN** a server filter does not reliably distinguish changes of the selected UUID
- **THEN** the client uses the objects of each candidate version, including deleted entries, and rejects a changed version list

#### Scenario: An object selector is verified for the platform

- **WHEN** a caller requests history.versions or history.object with a UUID on 8.5.1.1529
- **THEN** the client narrows the candidate list with mask 4 and one nonrecursive object reference, checks membership and reuses the selector for the consistency read
- **AND** commit verification still checks the entire committed version without an object filter

### Requirement: Точное восстановление файлов после смены имени или UUID

Восстановление SHALL учитывать проверенную разницу файлов одного владельца по старому пути и отличать её от неполного набора файлов обычной адресной правки.

#### Scenario: Восстановление прежнего имени с удалением модуля

- **WHEN** сравнение версий подтверждает отсутствие модуля в целевой версии переименованной формы
- **THEN** пакет возвращает прежнее имя и поток формы без текущего текста модуля
- **AND** режим восстановления не меняет правила обычной адресной правки или правки другой формы

#### Scenario: Замена дочернего объекта по тому же пути

- **WHEN** в полном описании владельца старый и восстанавливаемый объекты имеют один путь и разные UUID
- **THEN** пакет удаляет текущий UUID и создаёт исторический, независимо от порядка обработки входных файлов
- **AND** сохраняются проверки исходного владельца, состава коллекции и допустимости восстановления

### Requirement: Текст модулей в нативном сравнении истории

CRS SHALL показывать через CLI и MCP разницу BSL из распознанных нативных потоков при сравнении истории без преобразования в XML и без дополнительных запросов контекста. Исходные признаки изменения и контрольные суммы потоков SHALL сохраняться.

#### Scenario: Изменился контейнер модуля

- **WHEN** в нативной истории сравниваются разные тексты одного модуля
- **THEN** доступна построчная разница в заданном направлении в пределах лимита

#### Scenario: Служебные изменения или нечитаемый текст

- **WHEN** различаются байты потока, но текст совпадает или недоступен
- **THEN** совпадение текста отличается от отсутствия возможности прочесть модуль

### Requirement: Адресное чтение имён авторов истории

CRS SHALL использовать подтверждённый корень текущего хранилища для чтения имён авторов на проверенной платформе. Параметр include_user_names для history.versions SHALL добавлять user_name по запросу, сохраняя user и обычный формат без параметра.

#### Scenario: Публикация истории компонента

- **WHEN** несколько версий CF или CFE публикуются по отдельности и корень подтверждён на 8.3.27.1936
- **THEN** один запрос имён содержит только ссылку на корень компонента и removed=true
- **AND** Git сохраняет автора, UUID, дату, номер, метки и комментарий каждого помещения

#### Scenario: Предпросмотр без имён

- **WHEN** Workspace строит предварительный план в режиме per_revision
- **THEN** проверяются заголовки версий, непрерывность и допустимость регистраций без запроса имён

#### Scenario: Отбор по имени и совместимость

- **WHEN** CLI или MCP фильтрует историю по имени или запрашивает имена
- **THEN** используется единое сопоставление с учётом удалённых авторов
- **AND** при отсутствии корня, неподтверждённой платформе или недостающем имени используется прежний полный запрос
- **AND** неизвестное имя возвращается как null, в Git остаётся UUID, ошибки соединения и некорректные ответы не скрываются
