# native-commit-graph Specification

## Purpose

Формировать дескрипторы графа в формате, который хранилище 1С принимает при записи нативного пакета.

## Requirements

### Requirement: Двоичные версии дескрипторов графа

CRS SHALL записывать поля original и local каждого дескриптора графа как 20 байт в base64. Для исходных UUID из снимка CRS SHALL использовать байты UUID в порядке little-endian и четыре нулевых байта CRC. Для готовых версий пакета CRS SHALL сохранять все 20 байт, включая CRC. Исходные метаданные SHALL оставаться доступными в исходном формате.

#### Scenario: Правка формы при неизменном владельце

- **WHEN** пакет меняет модуль формы, а в граф входят её неизменённый владелец и соседние объекты
- **THEN** оба поля версии у каждого дескриптора имеют двоичный формат и пакет содержит только запланированную запись формы

#### Scenario: Граф потомков содержит уже подготовленную запись

- **WHEN** дескриптор потомка берётся из метаданных пакета и содержит готовую версию
- **THEN** CRS сохраняет исходные байты UUID и CRC этой версии

### Requirement: Validate Configuration default roles as typed native references

When the Configuration declares default roles, packet preparation SHALL
verify the native role list and its companion scalar against the Role
identities in each verified source or target declaration. Only proven
MDObjectRef wrappers in that list SHALL be excluded from generic UUID-count
comparison.

#### Scenario: Compile a change to default roles

- **WHEN** ibcmd-rs compiles a whole root declaration with an added, removed or replaced default role
- **THEN** preparation binds the resulting role UUIDs and retains the normal source and target graph checks
- **AND** the inverse export represents the requested list

#### Scenario: Reject invalid native bindings

- **WHEN** the default role list or companion scalar differs from the declared UUIDs
- **THEN** packet preparation fails
- **AND** an extra wrapper UUID outside the verified property remains subject to ordinary validation

### Requirement: Omit unchanged document and catalog form records

Across supported preparation profiles, CRS SHALL omit an unchanged managed form record when only its verified path derived from its renamed document or catalog changes. The form SHALL remain in the owner's graph and its new paths SHALL remain in the local baseline.

#### Scenario: An existing document is renamed without a form edit

- **WHEN** the compiled form has its original identity, declaration, bindings, position and streams and its native path changes only by the verified new name of its directly owning document with the same UUID
- **THEN** the packet omits the form from its requests and changes
- **AND** the graph preserves the form's identity and its registration under the changed document

#### Scenario: An existing catalog with two unchanged forms is renamed

- **WHEN** a catalog retains its UUID and the native body, streams, and graph identity of both forms remain unchanged apart from their derived paths
- **THEN** the packet contains the renamed catalog and omits both unchanged form records
- **AND** the graph preserves both form UUIDs and their order under the catalog

#### Scenario: The form is edited in the same placement

- **WHEN** the renamed owner has a form with a real change to its declaration or streams
- **THEN** the packet includes the edited form and all required changed streams

#### Scenario: The observed descriptor differs from the recognized native path

- **WHEN** a supported platform returns a form descriptor that cannot be verified as the unchanged child's derived path
- **THEN** the preparation retains the existing selection behavior

### Requirement: Общая подготовка дескрипторов составного помещения

Полная, частичная, адресная подготовка и CFE SHALL формировать описания изменений и `requested` из проверенных заголовков и явного состава пакета через общий механизм.

#### Scenario: Сохраняются исходные версии и порядок

- **WHEN** пакет содержит изменённые, сохранённые и удалённые объекты
- **THEN** дескрипторы соответствуют версиям заголовков, подтверждённые CRC исходных версий сохраняются и порядок выбранного маршрута соблюдается

#### Scenario: Участие в графе и запросе различается

- **WHEN** проверенный сценарий требует передать прежний дескриптор языка с изменённой позицией или пропустить служебный дескриптор неизменённой формы в запросе
- **THEN** состав `requested` соответствует сценарию, а сохранённое тело и его потоки отсутствуют среди новых записей пакета

### Requirement: Reconcile verified calculation resource dependencies in CFE

CRS SHALL derive dependencies of an existing own calculation chart from its
verified declaration and predefined calculation stream, including when only
the stream changes. It SHALL preserve a dependency while either source still
refers to it.

#### Scenario: A leading calculation type points to a different plan

- **WHEN** a whole predefined calculation resource introduces a verified cross-plan link and leaves its declaration unchanged
- **THEN** the commit graph includes the provider and the package only changes the resource of its owner
- **AND** the unchanged provider is outside the capture list

#### Scenario: The last reference to the provider is removed

- **WHEN** the edited declaration and predefined resource no longer reference a provider
- **THEN** the final graph removes that dependency while preserving the other relations

#### Scenario: An existing plan gains or loses its complete resource

- **WHEN** a whole predefined calculation resource with a cross-plan link is added or removed
- **THEN** the graph reflects that link whenever it is present in the declaration or in the resulting resource

### Requirement: Scope existing addressed content to reviewed objects
For an addressed edit of existing content without structural changes, preparation SHALL derive the binary descriptor, parent and presence sets from the same verified objects as the requested RPC list. Additional metadata read for compilation SHALL NOT implicitly expand the graph or capture set.

#### Scenario: Explicit module removal with a form edit
- **WHEN** an existing owner loses modules while an existing form receives a module change and the source context contains unrelated objects
- **THEN** the packet graph and request SHALL include just the owner and form
- **AND** strict planning SHALL verify the retained sibling streams, native references and reviewed descriptors before capture

#### Scenario: A graph has an unreviewed descriptor
- **WHEN** a graph contains an additional object without a corresponding request or an explicit retained-object proof
- **THEN** strict inspection SHALL continue to reject the packet
