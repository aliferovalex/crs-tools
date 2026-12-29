# shared-repository-baseline-audit Specification

## Purpose

Provide independent Git review snapshots for related 1C repositories and measure which native records can be reused from an existing baseline using read-only evidence.

## Requirements

### Requirement: Preserve independent snapshot provenance in shared Git storage

Each source reference in a shared Git repository SHALL identify one independently pinned 1C repository by selected endpoint, repository identity and revision. A review worktree SHALL resolve to the recorded snapshot commit. Published partial snapshots SHALL retain their export coverage status.

#### Scenario: Two profiles share one Git object database

- **WHEN** snapshots from two repositories are published in one bare Git repository
- **THEN** each source reference records its own repository identity and revision
- **AND** each worktree opens its corresponding commit independently of subsequent source reference updates.

### Requirement: Measure native reuse from verified evidence

The audit SHALL distinguish verified reusable records, candidates with matching repository tokens, and records requiring a target read. It SHALL state the scope and report packed byte totals where sizes are known. It SHALL perform read operations only against the 1C repositories.

#### Scenario: A native stream and object body have matching tokens

- **WHEN** an independently pinned target advertises a supported packed content hash matching the cached stream and its owner is verified
- **THEN** the audit counts that stream as reusable
- **AND** a matching object token without byte evidence is counted as a candidate.

#### Scenario: Cloned revision 5 repositories have equal UUID version tokens

- **WHEN** independently pinned repositories share a repository UUID and advertise equal revision 5 tokens for bodies or streams
- **THEN** the audit counts those entries as candidates rather than byte-verified reuse
- **AND** the source references identify each clone by its own endpoint and pinned revision.

### Requirement: Check candidate revision 5 reuse with addressed byte comparisons

A clone baseline experiment SHALL pin the target repository and local source generation. It SHALL independently compare sample target records against source records using the same registration and version tokens. It SHALL report compressed and decoded byte agreement and the tested scope separately.

#### Scenario: An equal revision 5 token is independently sampled

- **WHEN** an addressed target snapshot returns a sampled record advertised with a matching token
- **THEN** the audit compares the source and target payloads and reports any disagreement
- **AND** unsampled records retain candidate status.

### Requirement: Assemble an experimental clone overlay from the target delta

The experiment SHALL use target metadata to select addressed changes and define the final inventory. It SHALL exclude source-only entries and preserve the source generation. The resulting evidence SHALL identify its scope and whether content is materialized to a standalone file.

#### Scenario: Some target records differ from the source generation

- **WHEN** the pinned target advertises changed, added or removed records
- **THEN** the experiment reads changed and added records from the target and omits removals
- **AND** the assembled image is labelled experimental while reused bytes lack independent verification.

#### Scenario: An owner body changes while its stream keeps the same token

- **WHEN** the owner registration and stream key still match and only the owner body token differs
- **THEN** the experiment addresses the changed body independently
- **AND** it keeps the stream as a reuse candidate without requesting the stream payload as part of the delta.

### Requirement: Reuse revision 6 packed streams without requesting target payloads

An addressed baseline experiment SHALL use the separately pinned target inventory to identify active stream owners and keys. It SHALL reuse a local packed record only when its SHA-1 equals the complete target stream token. It SHALL read unmatched streams and obtain independent evidence for target object bodies. It SHALL measure actual traffic and report the requested and returned keys for the optimized route.

#### Scenario: An active target stream matches a different repository's cache

- **WHEN** the pinned target advertises a revision 6 token and a locally retained stream at the verified owner and key hashes to that token
- **THEN** the optimized request and response omit that stream
- **AND** the assembled target baseline preserves the exact packed bytes and target token.

#### Scenario: A local candidate has a different packed hash

- **WHEN** the source candidate is missing or its SHA-1 differs from the target token
- **THEN** the experiment reads the stream from the target and verifies its hash before assembly.

### Requirement: Refresh a native CFE baseline from a verified packed stream cache

The CLI SHALL refresh a complete native CFE at an independently pinned revision 6 target. It SHALL accept a same-root compatible CFE template and optionally a native archive verified against that CFE. It SHALL assemble target bodies with the exact packed streams verified by the target's full tokens, validate the resulting CFE, and publish it to a new local file only after rechecking the target revision.

#### Scenario: An older cache contains some of the target streams

- **WHEN** a caller refreshes a CFE using another repository's cache and matching streams
- **THEN** the CLI reads target bodies and only the streams without a verified local match
- **AND** the assembled CFE preserves the target inventory and packed stream hashes.

#### Scenario: The template belongs to a different configuration root or format

- **WHEN** the template's root or CFE storage format differs from the supported target format
- **THEN** refresh fails without publishing the output file.

### Requirement: Refresh a native CF cache from verified streams of another repository

The CLI SHALL independently pin the source generation and target revision. It SHALL use only matching packed SHA-1 values advertised by revision 6 to reuse streams registered under the same object and stream key. It SHALL read required target bodies and unmatched streams, check the exact resulting inventory and publish the target cache generation only after rechecking the target revision.

#### Scenario: An independently pinned main configuration matches cached stream content

- **WHEN** a caller supplies a compatible main configuration cache and the target advertises matching full packed hashes
- **THEN** the CLI reads target bodies and unmatched streams and omits the verified streams from payload requests
- **AND** the published CF retains the exact cached packed stream bytes and is bound to the target revision.

#### Scenario: An existing target cache has a new version of a stream

- **WHEN** the normal target delta requires the stream and the independent source verifies its packed hash
- **THEN** the CLI uses the verified local stream and reads only the remaining target delta
- **AND** it preserves the normal target cache generation and revision checks.

#### Scenario: The target advertises matching revision 5 UUID tokens

- **WHEN** the cross-cache plan finds matching UUID tokens without target packed content hashes
- **THEN** the CLI reports candidates and zero verified reuse for those tokens
- **AND** plan-only inspection does not request bodies or streams, and initialization without verified matches leaves the target cache untouched.

### Requirement: Refresh an existing CF from version-relative repository metadata

The CLI SHALL use the native cache's pinned revision as a nonzero updateInfo base after verifying it belongs to the target history. It SHALL preserve the existing cache checks, apply the returned descriptor changes and explicit removals, and address only the required native records. It SHALL preserve the published generation if provenance or payload verification fails.

#### Scenario: An existing CF cache advances to a later revision

- **WHEN** the server identifies the pinned target and provides changed metadata relative to the verified base
- **THEN** the CLI uses that metadata to plan and verify the addressed payloads without requesting the complete graph
- **AND** unchanged records are retained and explicitly deleted records are excluded.

#### Scenario: Verification without publishing a generation

- **WHEN** a caller requests plan-only delta refresh
- **THEN** the CLI checks the same inventory and required payloads
- **AND** returns the verified selection without publishing a CF.

#### Scenario: The cache revision is absent from the target history

- **WHEN** the target does not contain the cached starting revision
- **THEN** the CLI reports the mismatch before requesting updateInfo and preserves the local cache.

### Requirement: Git snapshot contains the configuration and extensions of an environment

CRS SHALL publish one review snapshot for a configured environment with main configuration XML under `src/cf` and extension XML under `src/cfe/<name>`. CRS SHALL record the independently verified repository identity, endpoint, target revision and coverage of each component in the snapshot manifest. It SHALL preserve a previous branch tip if component validation or the expected-tip update fails.

#### Scenario: An extension advances and the main configuration stays at the same revision

- **WHEN** a configured extension supplies a verified later revision while the main configuration and the other extensions are unchanged
- **THEN** the new commit updates the extension subtree and the manifest and preserves the other subtree identities.

#### Scenario: A component has incomplete export coverage

- **WHEN** an accepted component export has partial coverage
- **THEN** the manifest identifies the partial coverage, and the publication requires confirmed deletion evidence before treating an unexported path as removed.

#### Scenario: A worktree has local edits

- **WHEN** a new verified snapshot advances the source reference while a review worktree has local edits
- **THEN** CRS preserves the local checkout and exposes the new snapshot through its source reference.

### Requirement: Preview synchronization from an explicit environment registry

CRS SHALL expose a read-only workspace.sync preview through CLI and MCP for a configured CF and named extensions. It SHALL identify the source branch, previous and current revisions, and per-component actions without fetching configuration data, compiling, writing Git or changing a checkout or repository.

#### Scenario: An existing snapshot gains another extension

- **WHEN** an environment includes a new extension, a changed source and a verified unchanged source
- **THEN** CRS plans initial export, refresh and reuse respectively, preserving the independent version of each source.

#### Scenario: A selected-object pilot is present

- **WHEN** a legacy selection matches the current main version
- **THEN** CRS still plans initial publication of the main configuration.

#### Scenario: Inconsistent or unavailable component

- **WHEN** a source cannot be confirmed, a stored path disappears, or a revision or binding conflicts
- **THEN** the preview is blocked, identifies the affected path and reports other component results without substituting a source or planning deletion.

#### Scenario: An agent inspects the workspace tool catalog

- **WHEN** the MCP client lists workspace operations
- **THEN** it distinguishes the read-only environment preview from the separate existing single-profile workspace.refresh operation that can write local files.

### Requirement: Apply environment sync to local Git only

CRS SHALL default workspace.sync to preview. Only explicit boolean dry_run=false SHALL allow local publication. It SHALL read 1C repositories without mutation, preserve existing unchanged component tree IDs, verify each new export and recheck all source heads before a single conditional branch update.

#### Scenario: Add several extensions to an existing snapshot

- **WHEN** a configured extension has no previous tree and the previous components have not changed
- **THEN** CRS exports the new extension from verified native data, reuses the unchanged subtrees without downloading their content and publishes a single successor commit.

#### Scenario: An export or final check fails

- **WHEN** a component is unavailable, deleted from the registry, fails native verification, changes revision during staging, or the branch tip is stale
- **THEN** CRS refuses publication without changing the branch or checking out files.

#### Scenario: Repeating a successful synchronization

- **WHEN** every registered component already matches the published snapshot
- **THEN** CRS returns the same commit without invoking the exporter or creating another commit.

### Requirement: Sparse task worktree from a local environment

The CLI and MCP SHALL create a new local task branch and sparse linked worktree from the checked storage branch of a named environment, without contacting any 1C server or updating the storage branch.

#### Scenario: Selected objects in multiple components

- **WHEN** a caller supplies a new task name and literal paths in the main configuration and an extension
- **THEN** the worktree SHALL start at the pinned storage commit and contain the manifest, selected component roots, requested files, matching object subtrees for declarations and available ancestor declarations
- **AND** the response SHALL identify the commit, branch, checkout, component versions and selected files

#### Scenario: Invalid or conflicting selection

- **WHEN** the expected commit differs, a selected component is not bound to the mirror, a path is unsafe or missing, or the branch or destination already exists
- **THEN** the command SHALL fail without overwriting existing branches or working files

### Requirement: Update a sparse task from its environment

The CLI and MCP SHALL provide workspace.update with a non-applying preview by default. It SHALL read the environment using workspace.sync unless explicitly asked to use the local mirror only. It SHALL never write to 1C.

#### Scenario: New component versions

- **WHEN** a preview finds new versions that have not yet been published locally
- **THEN** the response SHALL distinguish pending refresh from the conflict assessment of known commits
- **AND** an explicit apply SHALL synchronize the mirror first and assess the resulting commit

#### Scenario: Localized module changes on a partial mirror

- **WHEN** the delta and scoped exports prove unchanged bodies, paths and non-module files against the previous partial index
- **THEN** synchronization MAY reuse the previous tree and replace only verified changed modules
- **AND** an incomplete proof SHALL NOT be published as a module-only update

#### Scenario: Independent task edits

- **WHEN** the verified mirror has advanced without conflicting task changes
- **THEN** apply SHALL integrate the pinned commit, retain local edits and existing task commits, and preserve sparse checkout
- **AND** repeating the update on the same commit SHALL not create an extra commit

#### Scenario: Conflicts or stale bindings

- **WHEN** incoming paths conflict with staged, unstaged, untracked or committed changes
- **THEN** the response SHALL identify conflicts and preserve the task branch, index contents and working files
- **AND** an unrelated checkout or stale expected commit SHALL be rejected

### Requirement: Merge independent BSL edits during task updates

For existing regular UTF-8 BSL modules in configuration and extension trees, workspace.update SHALL combine independent line edits relative to the shared base. The CLI and MCP SHALL return sorted auto_merged paths for proven combinations. The operation SHALL never write to 1C.

#### Scenario: Independent lines and staged changes

- **WHEN** a module has independent incoming and task edits, including adjacent replaced lines
- **THEN** preview SHALL identify the module without editing the task
- **AND** apply SHALL preserve the separate committed, staged and unstaged edits and the original bytes of unaffected lines
- **AND** repeating the update SHALL leave the result unchanged

#### Scenario: Ambiguity or competing edits

- **WHEN** competing edits affect the same lines or insertion point, or a collision cannot be safely merged
- **THEN** the conflicting paths SHALL block the entire task update without writing conflict markers or losing local changes
- **AND** collisions without a supported merge strategy, untracked files and deleted modules SHALL retain the existing file-level checks

### Requirement: Merge independent XML properties during task updates

For existing UTF-8 CF and CFE metadata declarations workspace.update SHALL combine independent edits to distinct existing properties of UUID-identified objects. Preview and apply SHALL share the same eligibility rules as well as the auto_merged and conflicts fields. No operation SHALL write to 1C.

#### Scenario: Distinct properties in a stable declaration

- **WHEN** the two sides change different qualified property names on a stable object, even on one line
- **THEN** the result SHALL contain the independently changed elements and preserve all other bytes
- **AND** identical edits SHALL be applied once and separate committed, staged and working changes SHALL remain separate

#### Scenario: Ambiguous or unsupported XML

- **WHEN** both sides change one property differently, identity or structure changes, or the declaration cannot be verified
- **THEN** the path SHALL block the entire task update and the task files, index and branch SHALL be preserved
- **AND** XML SHALL never be resolved using the line merge strategy

### Requirement: Merge independent managed form edits during task updates

For existing managed form layouts of CF and CFE workspace.update SHALL combine independent edits to properties of stable, uniquely identified owners. Preview and apply SHALL use the same rules and report eligible files in auto_merged and incompatible files in conflicts. No operation SHALL write to 1C.

#### Scenario: Different controls or different properties

- **WHEN** the two sides change different properties on one control or properties on distinct controls of a managed form
- **THEN** the resulting XML SHALL preserve both changes, the control hierarchy, inherited base and unaffected bytes
- **AND** committed, staged and working edits SHALL remain separate

#### Scenario: Conflicting edits or structural ambiguity

- **WHEN** the same property is edited differently or the identity, containment, order or inherited base cannot be verified
- **THEN** the file SHALL block the entire task update without changing task files, index or branch
- **AND** the operation SHALL NOT fall back to a line-based merge

### Requirement: Reconcile managed form control hierarchy during task updates

For managed CF and CFE layouts workspace.update SHALL combine independent additions, deletions, reorders and moves within the active ChildItems tree with compatible edits on both sides. Matching SHALL require unambiguous control identities and verified ordering. The existing preview, auto_merged, conflicts and staging contracts SHALL apply. The operation SHALL NOT write to 1C.

#### Scenario: Compatible tree changes

- **WHEN** independent controls are inserted, deleted or repositioned and the resulting parent and order can be verified
- **THEN** the resulting form SHALL contain each surviving control exactly once at the resolved location
- **AND** an independent property change to a moved control SHALL follow that control without modifying inherited BaseForm

#### Scenario: Competing structural edits

- **WHEN** deletion competes with an edit or move, identities collide, destinations disagree, a cycle appears or ordering is ambiguous
- **THEN** the entire task update SHALL be blocked without rewriting the task files, index or branch
- **AND** the operation SHALL never silently renumber controls or use a text merge

### Requirement: Review an environment task before preparing a local packet
CLI and MCP SHALL present effective task changes including committed, staged, unstaged and new non-ignored files, separate incoming changes, and a digest over exact inputs. The comparison SHALL check repository heads by default and distinguish an offline preview.

#### Scenario: Sparse checkout with upstream activity
- **WHEN** the environment has advanced and only part of its tree is materialized
- **THEN** the comparison reports incoming changes or pending refresh separately and does not propose deletion of skipped paths

### Requirement: Prepare one reviewed component without repository writes
Preparation SHALL require a matching review digest, current component binding and integrated mirror. It SHALL use existing local packet preparation for the selected component and verify packet provenance without capture, placement or changing the task.

#### Scenario: Prepare a reviewed module
- **WHEN** a single existing BSL module changes and its reviewed source is current
- **THEN** preparation selects the registered profile, checks the original module digest and returns the local packet for subsequent planning

#### Scenario: Ambiguous or stale input
- **WHEN** the task changes after review, multiple changed components lack a selection, the server advances or the packet belongs to another revision
- **THEN** preparation refuses to publish a successful result

### Requirement: Unified environment sources after local baseline updates

Для явно подключённой среды CRS SHALL автоматически синхронизировать локальную ветку среды, общую XML-основу анализа и все зарегистрированные расширения после обновления основы. Записи в хранилища 1С запрещены.

#### Scenario: Согласованная публикация

- **WHEN** пользователь обновил основу или применил синхронизацию среды
- **THEN** стабильные исходники src/cf соответствуют основе CRS и индексу RLM, а src/cfe содержит полные деревья расширений из того же коммита
- **AND** повтор без изменений сохраняет коммит и не пересоздаёт файлы

#### Scenario: Отдельное обновление расширения

- **WHEN** изменилась версия только одного расширения
- **THEN** публикация сохраняет остальные деревья и актуализирует исходники изменённого расширения

#### Scenario: Незавершённое обновление

- **WHEN** версии расходятся, локальная правка мешает замене или индекс не обновился
- **THEN** система сообщает о незавершённой синхронизации, сохраняя проверенную основу и локальные правки
- **AND** повтор может завершить синхронизацию при уже опубликованном коммите

#### Scenario: Предпросмотр

- **WHEN** пользователь запрашивает только план синхронизации
- **THEN** Git, исходники и индекс остаются неизменными

#### Scenario: Изменение формы со встроенными типами

- **WHEN** адресная выгрузка формы встречает тип из проверенного реестра платформы
- **THEN** CRS исключает его из поиска владельцев в конфигурации, сохраняя проверку пользовательских типов и результата компилятора

### Requirement: Git environment without a separate editable XML directory

Для явно привязанной Git-среды CRS SHALL поддерживать workspace.init без параметра directory. Активная основа, Git и подключённый индекс анализа сохраняют проверку согласованности.

#### Scenario: Инициализация без рабочей папки

- **WHEN** профиль связан с Git-средой и путь к рабочей папке не передан
- **THEN** CLI и MCP разрешают создание и повторное использование основы без отдельной редактируемой выгрузки
- **AND** последующая частичная дельта не требует рабочего маркера и не записывает правки в каталог анализа

#### Scenario: Безопасная смена режима

- **WHEN** существует активная основа с отдельной рабочей копией
- **THEN** переход проверяет идентичность и содержимое рабочей копии и сохраняет неизменяемый снимок без повторной выгрузки
- **AND** при локальных изменениях переход прерывается и файлы сохраняются

#### Scenario: Сохранение обычного рабочего каталога
- **WHEN** отсутствует Git или привязка либо пользователь указывает отдельную рабочую папку
- **THEN** инициализация завершается до обновления файлов и запросов к серверу
- **AND** для выбора файлов и слияния используются задачи Git, а восстановление прежних конфликтов доступно отдельно локально

### Requirement: One verified update plan for a managed environment

Для среды с едиными исходниками и привязкой профиля к этой среде CRS SHALL использовать один порядок проверки версий, актуализации основы, публикации Git, обновления исходников, индексации и очистки при инициализации и применении синхронизации. План фиксирует исходный коммит и версии компонентов. Обновление не записывает данные в хранилища 1С.

#### Scenario: Одинаковые версии и режим основы

- **WHEN** инициализация с синхронизацией и прямое применение синхронизации получают одинаковые версии и режим основы
- **THEN** оба пути приводят к одной версии основы, одинаковым деревьям Git, исходникам и готовому индексу
- **AND** актуальный коммит сам по себе не подтверждает актуальность локальной основы

#### Scenario: Защита от устаревшего плана

- **WHEN** запрошен предпросмотр или при применении не совпадает ожидаемый коммит
- **THEN** обновление основы, публикация, индексация и очистка не выполняются
- **AND** при расхождении полученной версии основы с выбранной публикация останавливается

#### Scenario: Повтор после локального сбоя

- **WHEN** обновление исходников или индекса прервалось после публикации
- **THEN** результат показывает незавершённый этап, проверенный коммит сохраняется, очистка откладывается
- **AND** при повторе на тех же версиях пропускаются повторная выгрузка компонентов и создание коммита

#### Scenario: Передача изменений между этапами

- **WHEN** меняются отслеживаемые файлы основной конфигурации или расширения
- **THEN** этап обновления исходников различает добавленные, изменённые и удалённые пути относительно своего последнего состояния, в том числе при повторе без нового коммита
- **AND** незавершённые замены сверяются с локальными файлами перед записью

### Requirement: Read-only workspace status

CRS SHALL возвращать в CLI и MCP сводный статус среды с состоянием компонентов, кэша, XML, Git, общих исходников, RLM и при выборе задачи её ветки. Статус не должен менять рабочие файлы, локальные указатели или хранилища.

#### Scenario: Без сети

- **WHEN** агент запрашивает статус без явной сетевой проверки
- **THEN** доступны локальные версии, расхождения и следующий шаг без входа на сервер и чтения содержимого CF
- **AND** актуальность сервера не объявляется подтверждённой

#### Scenario: Проверка источников и задачи

- **WHEN** агент включает сверку или передаёт имя задачи
- **THEN** для сверки используется только предпросмотр, а состояние задачи определяется по её ветке, общему предку и локальным правкам
- **AND** при расхождении источников сначала предлагается обновить зеркало

#### Scenario: Режимы и сбои

- **WHEN** среда хранится только в Git либо публикация исходников или индекса не завершилась
- **THEN** отсутствие ненастроенных слоёв допустимо, а незавершённое обновление настроенного слоя отражается в статусе

### Requirement: Resume interrupted environment exports

CRS SHALL при повторном применении синхронизации использовать проверенные выгрузки компонентов, пережившие сбой до публикации Git, и показывать их в результате.

#### Scenario: Сбой на следующем компоненте

- **WHEN** применение прервано после успешной выгрузки части компонентов
- **THEN** ветка среды сохраняет исходное состояние, а повтор на тех же версиях пропускает готовые выгрузки
- **AND** итоговые деревья и манифест совпадают с непрерывной синхронизацией

#### Scenario: Недействительные результаты

- **WHEN** изменились версия, привязка, исходный коммит или данные сохранённого компонента
- **THEN** компонент не используется до новой успешной выгрузки и проверки
- **AND** остальные действительные компоненты остаются доступными

#### Scenario: Границы публикации

- **WHEN** выполнен предпросмотр или повторное применение
- **THEN** предпросмотр не изменяет служебное состояние, а применение сохраняет проверки версий и единое переключение ветки
- **AND** после успеха служебные ссылки завершённого запуска удаляются без изменения других сред и хранилищ 1С

### Requirement: Verified keyed workspace index access

CRS SHALL читать выбранные записи нативного и XML-индексов SQLite по ключам с проверкой привязки снимка и контрольных сумм.

#### Scenario: Ограниченная выборка

- **WHEN** известны идентификаторы владельцев, файлов или потоков
- **THEN** адресный запрос распаковывает только нужные группы и возвращает запрошенные данные в соответствии с полным индексом
- **AND** отсутствующий ключ не подменяется другим ключом из той же группы

#### Scenario: Проверка целостности

- **WHEN** нарушена привязка снимка, состав групп или контрольная сумма читаемой группы
- **THEN** чтение останавливается до использования данных
- **AND** полный аудит продолжает проверять все группы

#### Scenario: Совместимость подготовки

- **WHEN** выполняется локальная подготовка модуля, формы или метаданных с одинаковыми входами и служебными UUID
- **THEN** сохраняются состав и байты пакета, исходные версии и diff
- **AND** прежний встроенный JSON остаётся доступен, операции со всем составом сохраняют полный обход

### Requirement: Проверка восстановления нативного снимка из SQLite

При оценке SQLite как источника нативных данных CRS SHALL проверять весь набор записей, включая служебные и крупные потоки, по независимому индексу исходной версии.

#### Scenario: Поток больше допустимого значения SQLite

- **WHEN** одна упакованная запись превышает лимит BLOB
- **THEN** опыт сохраняет её последовательностью ограниченных блоков и проверяет размер и хеш собранной записи

#### Scenario: Восстановление исходной версии

- **WHEN** из изолированной базы собран CF
- **THEN** его записи, упакованные байты и контрольные суммы распакованных данных совпадают с исходной версией
- **AND** при повреждении или потере блока проверка не подтверждает эквивалентность

### Requirement: Оценка общего хранения нативных записей

При сравнении локальных снимков CRS SHALL отличать повторное использование полезных данных от фактической экономии после учёта независимых наборов привязок и индексов.

#### Scenario: Общая база нескольких сред

- **WHEN** сравниваются сжатые записи проверенных поколений
- **THEN** совпадающие по SHA-256 и длине данные учитываются один раз с независимыми именами, порядком и атрибутами каждого снимка
- **AND** результат отдельно показывает объёмы исходных CF, уникальных сжатых записей и общей базы с индексами

#### Scenario: Различие представления

- **WHEN** два объекта имеют одинаковые имена или одинаковое распакованное содержимое при разных SHA-256 сжатых байтов
- **THEN** их сжатые данные учитываются отдельно независимо от версий хранилищ

### Requirement: Общий нативный кэш основных конфигураций

CRS SHALL разделять сжатые данные по SHA-256 и длине в SQLite с отдельными проверяемыми привязками каждой среды и сборкой CF по требованию.

#### Scenario: Две среды с одинаковыми данными

- **WHEN** заполнены снимки двух независимых кэшей
- **THEN** одинаковые сжатые байты занимают один набор блоков, а версии, владельцы и имена принадлежат своей среде
- **AND** крупная запись хранится ограниченными частями

#### Scenario: Обновление одной среды

- **WHEN** предыдущая версия есть в истории целевого хранилища
- **THEN** CRS применяет DevDepot_updateInfo и адресные снимки без полного графа и полной сборки CF
- **AND** вместе с публикацией удаляет только данные без ссылок
- **AND** сбой или смена исходного поколения не публикует частичную дельту

#### Scenario: Сборка для потребителя CF

- **WHEN** требуется полный CF для XML или запрошена его явная сборка
- **THEN** CRS проверяет состав, версии и контрольные суммы перед публикацией локального поколения
- **AND** потеря или повреждение блока не заменяет действующее поколение

#### Scenario: Совместимость с независимой основой

- **WHEN** общий каталог не настроен
- **THEN** сохраняется существующий маршрут CF без общей SQLite

### Requirement: Автоматический выбор проверяемых нативных записей
При адресной подготовке по индексу CRS SHALL использовать проверенные данные SQLite, затем доступные недостающие записи локального CF с доказательством сжатых байтов, затем адресное получение оставшихся данных без параметра выбора источника.

#### Scenario: Пропущен локальный поток
- **WHEN** поток отсутствует в SQLite, но есть в CF закреплённой основы с проверяемым размером и хешем
- **THEN** поток не запрашивается из хранилища и результат подготовки эквивалентен чтению из SQLite

#### Scenario: Повреждены локальные данные
- **WHEN** найденная запись не соответствует контрольной сумме
- **THEN** подготовка останавливается до компиляции и захвата

### Requirement: Нативное поколение Git-среды без постоянного CF
CRS SHALL допускать Git-основу основной конфигурации с проверенными привязками общей SQLite без постоянного полного контейнера.

#### Scenario: Повтор и адресное изменение
- **WHEN** опубликованная основа совпадает с версией и нативным индексом
- **THEN** проверка готовности, повтор и адресная подготовка работают без сборки полного CF

#### Scenario: Переход на следующую версию
- **WHEN** изменилась часть записей основной конфигурации
- **THEN** CRS читает исходный XML из Git и выбранные нативные записи двух версий без полной сборки, сохраняя возможность повторить прерванное обновление

#### Scenario: Запрос полного контейнера
- **WHEN** пользователь явно запросил CF или требуется полная выгрузка
- **THEN** CRS собирает и проверяет контейнер, сохраняет запрошенный файл либо освобождает временный после операции

#### Scenario: Недоступный источник
- **WHEN** подходящей версии данных нет или проверка целостности не прошла
- **THEN** операция останавливается без подмены закреплённой основы

### Requirement: Очистка устаревших нативных поколений
CRS SHALL после успешного обновления управляемой Git-среды с общей SQLite удалять только проверенные неиспользуемые локальные индексы и сообщать результат очистки.

#### Scenario: Завершение обновления или повтор на той же версии
- **WHEN** нативное поколение, XML, Git, исходники и индекс RLM согласованы после workspace.init или workspace.sync
- **THEN** старый индекс той же среды без CF и файловых потребителей освобождается вместе с его неиспользуемыми блоками SQLite
- **AND** текущий индекс, разделяемые блоки и объекты Git сохраняются

#### Scenario: Сбой или неподтверждённое владение
- **WHEN** публикация не завершена, указатели расходятся или принадлежность данных не подтверждена
- **THEN** CRS сохраняет необходимые для восстановления и непроверенные данные
- **AND** после устранения причины повторная очистка безопасна

#### Scenario: Файловая основа
- **WHEN** используются отдельные файловые снимки либо поколение содержит CF или дополнительные файлы
- **THEN** очистка индексов не удаляет такие данные

### Requirement: Предварительная оценка очистки поколений

CRS SHALL по запросу пользователя в статусе среды оценивать размер устаревших индексов без изменения кэша и без подключения к 1С при отключённой проверке сервера.

#### Scenario: Общие блоки
- **WHEN** несколько устаревших поколений используют один блок, который не нужен другим снимкам
- **THEN** объём блока учитывается один раз отдельно от размера файлов указателей
- **AND** блоки с оставшимися потребителями исключаются из расчёта

#### Scenario: Изменение основы
- **WHEN** обнаружена блокировка или нарушена привязка текущей основы
- **THEN** просмотр не предлагает очистку и не изменяет состояние публикации

#### Scenario: Без предварительного расчёта
- **WHEN** параметр preview_cleanup не включён
- **THEN** статус не вычисляет объём освобождаемых блоков

### Requirement: Завершение публикации с необязательным анализатором

CRS SHALL использовать единое условие готовности локальных данных при просмотре и освобождении устаревших индексов.

#### Scenario: Анализатор не подключён
- **WHEN** опубликованные исходники, XML и нативный кэш готовы, а RLM не настроен
- **THEN** отсутствие индекса RLM не мешает штатной проверке кандидатов

#### Scenario: Индекс не готов
- **WHEN** настроенный индекс устарел, публикация не завершена или отсутствует обязательный слой
- **THEN** расчёт и удаление откладываются до восстановления готовности

### Requirement: Однопроходное чтение описаний при импорте CF

При импорте CF в общий кэш и проверке восстановленного CF система SHALL получать имя и исходные атрибуты каждой записи из одного описания и проверять точное соответствие набора имён ожидаемой описи на всех поддерживаемых версиях Python.

#### Scenario: Сохранение непрозрачных атрибутов
- **WHEN** импортируется проверенный CF формата 15 или 16
- **THEN** описание и сжатые данные принадлежат одной записи исходного контейнера, включая служебные поля

#### Scenario: Позднее расхождение
- **WHEN** после обработки части записей обнаружено расхождение состава, дубль или ошибка чтения
- **THEN** поколение с неполным импортом не публикуется

### Requirement: Explicit migration before managed workspace reuse

CRS SHALL считать привязанную редактируемую папку прежнего формата препятствием для повторного использования управляемой среды, даже если совпали версии и индексы.

#### Scenario: Совпавшая версия со старой рабочей папкой
- **WHEN** заголовок активной основы всё ещё ссылается на прежнюю редактируемую папку
- **THEN** статус исключает готовность и рекомендует workspace.init при отсутствии блокировок
- **AND** применение синхронизации и bootstrap не публикуют среду и не запускают очистку или неявную миграцию

#### Scenario: Привязка уже переведена на Git
- **WHEN** после проверки чистоты папки и отсутствия связанных квитанций указатель уже переведён на Git
- **THEN** старый путь в неизменяемом манифесте не препятствует обычной проверке готовности и повторному использованию

### Requirement: Общая проверка потребителей при очистке среды

CRS SHALL проверять зависимости всех кандидатов перед освобождением индексов и сохранять данные незавершённых операций при расчёте и применении очистки.

#### Scenario: Незавершённое помещение
- **WHEN** квитанция привязана к прежней основе
- **THEN** прежняя версия, её XML и необходимые нативные данные не удаляются
- **AND** неизвестное состояние квитанции останавливает очистку

#### Scenario: Задачи на предыдущем коммите
- **WHEN** локальная задача опирается на старый коммит Git и не имеет незавершённой операции
- **THEN** удаление свободных индексов сохраняет коммит, ветку и правки задачи

#### Scenario: Повреждённая привязка
- **WHEN** хотя бы один кандидат нарушает связь с покрытием
- **THEN** просмотр и выполнение откладываются, все кандидаты остаются на месте

### Requirement: Завершение временной сборки CF при повторной инициализации

CRS SHALL сохранять назначение временного CF Git-среды с общей SQLite между запусками и удалять подтверждённый временный экземпляр после готовности всех запрошенных слоёв среды.

#### Scenario: Повтор после прерванной выгрузки
- **WHEN** инициализация остановилась после сборки и повтор использовал тот же CF
- **THEN** после успешной публикации CRS освобождает временный CF без новой сборки
- **AND** нативный индекс и XML из Git остаются доступны

#### Scenario: Среда ещё не готова
- **WHEN** синхронизация исходников или настроенного индекса RLM не завершилась
- **THEN** временный CF сохраняется до успешного завершения на том же поколении через workspace.init или workspace.sync

#### Scenario: Защита сохранённой копии
- **WHEN** пользователь явно запросил материализацию CF, в том числе повторно использовал временный файл, либо происхождение файла неизвестно
- **THEN** автоматическая очистка текущей сборки сохраняет этот файл

#### Scenario: Недостаточные доказательства для удаления
- **WHEN** экземпляр файла заменён, связан дополнительной ссылкой, нужен незавершённой операции или привязка общей SQLite не подтверждена
- **THEN** CRS сохраняет файл и откладывает очистку

### Requirement: Общий нативный кэш расширений

CRS SHALL при настроенной общей SQLite переиспользовать записи полного архива расширения ревизии 6 с привязкой к среде, компоненту, хранилищу и версии.

#### Scenario: Повторное получение архива
- **WHEN** есть проверенная версия запрошенного компонента
- **THEN** CRS восстанавливает архив с прежним SHA-256 без повторного получения полной версии из хранилища

#### Scenario: Смена версии и отказ
- **WHEN** версии различаются или повреждена запись
- **THEN** старая версия не выдаётся как текущая, а ошибка публикации не заменяет проверенное поколение

#### Scenario: Совместное хранение
- **WHEN** CF или другие расширения используют тот же блок
- **THEN** замена снимка сохраняет используемые блоки и независимые привязки

### Requirement: Постоянный индекс зависимостей расширения

CRS SHALL сохранять индекс зависимостей нативных записей CFE в общей SQLite в транзакции публикации проверенной версии с изоляцией сред и компонентов.

#### Scenario: Смена версии
- **WHEN** опубликован новый проверенный архив компонента
- **THEN** извлечение связей выполняется только для новых и изменённых записей, удалённые записи не участвуют в выборе, а владельцы определяются в новой версии

#### Scenario: Ошибка публикации
- **WHEN** публикация прервана либо нарушена привязка
- **THEN** предыдущий снимок и его индекс сохраняются согласованными

#### Scenario: Существующая база
- **WHEN** сохранённый архив создан до появления индекса
- **THEN** после проверки архива CRS может построить индекс локально без повторного получения версии

### Requirement: Инкрементальное обновление общей нативной основы расширения

CRS SHALL обновлять предыдущую проверенную версию CFE ревизии 6 той же среды, компонента, платформы и хранилища через DevDepot_updateInfo и адресные чтения без запроса полного архива и полного графа.

#### Scenario: Новая версия расширения
- **WHEN** история подтверждает исходную и более новую целевую версии
- **THEN** CRS объединяет неизменённые записи с изменёнными телами и недостающими потоками, исключает удалённые записи и проверяет состав, корень и SHA-1 упакованных потоков
- **AND** публикует снимок и индекс зависимостей в одной транзакции после повторной проверки версии

#### Scenario: Частичная коллекция изменённого владельца
- **WHEN** адресное описание содержит только часть регистраций
- **THEN** CRS восстанавливает полный состав по нативным телам и проверяет соответствие родителя и класса каждой регистрации

#### Scenario: Обновление модулей в Git
- **WHEN** прогретый кэш и Git имели одну исходную версию и меняются только модули
- **THEN** CRS использует обе проверенные локальные версии для проекции без повторного запроса той же дельты

#### Scenario: Противоречие при обновлении
- **WHEN** основа повреждена, история или дельта противоречивы либо версия изменилась во время чтения
- **THEN** CRS сохраняет прежнюю основу и не переходит к скачиванию полного архива

#### Scenario: Первичный и повторный запросы
- **WHEN** в общей SQLite нет основы компонента или уже сохранена целевая версия
- **THEN** полное получение разрешено только для отсутствующей основы, а совпавшая версия читается локально

### Requirement: Ограниченное чтение истории при обновлении основы

CRS SHALL при инкрементальном обновлении CF и CFE с известным номером основы запрашивать историю от этого номера включительно либо использовать уже подтверждённые в той же синхронизации границы того же хранилища, платформы и целевой версии.

#### Scenario: Переход на новую версию
- **WHEN** версия изменилась и номер предыдущей версии известен
- **THEN** CRS запрашивает серверный диапазон с исходной версией, подтверждает её номер и UUID и проверяет целевую версию
- **AND** для режима отдельных коммитов проверяет непрерывность и сохраняет авторов, комментарии и метки

#### Scenario: Старая основа
- **WHEN** нет ни сохранённого номера, ни проверенного диапазона
- **THEN** CRS устанавливает соответствие по истории и сохраняет подтверждённый номер вместе с UUID новой версии при успешной публикации

#### Scenario: Противоречие версий
- **WHEN** исходная версия отсутствует, номер относится к другому UUID либо ответ неоднозначен
- **THEN** CRS прекращает обновление до запроса дельты и сохраняет опубликованное поколение

### Requirement: Однократная проверка неизменной основы CF при обновлении
CRS SHALL использовать проверенный снимок общей SQLite только в пределах одного обновления CF и подтверждать его актуальность до публикации или выдачи предварительного результата.

#### Scenario: Изменились только данные хранилища
- **WHEN** общая база не менялась между планированием и применением дельты CF
- **THEN** исходные опись и таблица версий проверяются по одному разу, итоговые версии и опись нового поколения проходят самостоятельную проверку

#### Scenario: Во время получения дельты произошла запись
- **WHEN** другая операция записала данные в общую SQLite
- **THEN** CRS заново подтверждает исходный снимок либо прекращает обновление, а при смене поколения или нарушении целостности не публикует результат

#### Scenario: Вторая операция после завершения первой
- **WHEN** начинается новое обновление
- **THEN** CRS снова проверяет актуальный снимок и не использует данные предыдущего вызова

### Requirement: Нативное обновление кэша расширения без обязательной сборки CFE
CRS SHALL обновлять общую SQLite по проверенному нативному архиву расширения ревизии 6 без создания файла CFE, если потребителю достаточно нативных записей.

#### Scenario: Адресное обновление модулей
- **WHEN** есть проверенная предыдущая версия расширения и дельту можно спроецировать в Git по нативным записям
- **THEN** CRS проверяет и публикует записи и индекс зависимостей без сборки полного CFE и без повторной загрузки версии

#### Scenario: Требуется физический файл
- **WHEN** после обновления требуется полная выгрузка XML или явно запрошен CFE
- **THEN** CRS собирает и проверяет контейнер из соответствующего архива без повторного получения полной версии с сервера

#### Scenario: Недостоверный архив
- **WHEN** нарушены идентичность корня, регистрация объектов, соответствие потоков или целостность данных
- **THEN** CRS прекращает обновление без публикации повреждённого поколения

### Requirement: Offline synchronization progress

CRS SHALL показывать через workspace.status текущие применения синхронизации и ограниченную историю измерений выбранной среды отдельно от last_sync.

#### Scenario: Второй клиент наблюдает активный запуск

- **WHEN** другой процесс читает статус во время workspace.init или применения workspace.sync
- **THEN** видны идентификатор, этап, время и доступные показатели компонента и подготовленных версий
- **AND** last_sync_only не обращается к хранилищу и не обходит исходники

#### Scenario: Отказ или прерывание

- **WHEN** операция завершилась с ошибкой или процесс исчез
- **THEN** наблюдатель различает отказ и прерванный запуск и не объявляет их успешными
- **AND** сбой диагностической базы не изменяет результат самой операции

#### Scenario: Повтор и изоляция

- **WHEN** выполняется предпросмотр, параллельный запуск или повтор
- **THEN** предпросмотр не создаёт запись, запуски не смешиваются между собой и между средами
- **AND** история не содержит учётных данных, содержимого запросов или произвольного вывода программ
