# python-repository-object-reads Specification

## Purpose

Предоставлять поиск объектов, получение описаний по UUID и нативное чтение
через Python-клиент хранилища 1С в JSON CLI и MCP.

## Requirements

### Requirement: Поиск и описание на Python

CLI и MCP SHALL выполнять поиск и получение описания по UUID без OneScript.

#### Scenario: Поиск актуальных объектов

- **WHEN** пользователь ищет объекты по имени, UUID или классу
- **THEN** поиск использует согласованные актуальные описания
- **AND** сохраняет существующие поля, сортировку и пагинацию

#### Scenario: Описание по UUID без тела

- **WHEN** пользователь вызывает `objects.describe` или `crs_objects_describe`
- **THEN** результат содержит `description` и `repository_version`
- **AND** клиент не запрашивает тело объекта и потоки

#### Scenario: Изменение во время чтения описаний

- **WHEN** UUID версии хранилища или версия выбранного объекта меняется во время чтения
- **THEN** результат отклоняется целиком

### Requirement: Нативное чтение на Python

CLI и MCP SHALL возвращать полный нативный снимок объекта без OneScript и
ibcmd-rs по `objects.read` с `format="native"`.

#### Scenario: Тело и внешние потоки

- **WHEN** объект содержит внешние потоки
- **THEN** клиент получает тело и запрашивает потоки по версиям из его манифеста
- **AND** результат соответствует одной зафиксированной версии хранилища

#### Scenario: Повреждённый или неполный снимок

- **WHEN** снимок не соответствует описанию, повторное чтение возвращает другое тело или отсутствует требуемый поток
- **THEN** клиент возвращает ошибку, не выдавая частичный результат

#### Scenario: Файловая обработка ответа

- **WHEN** сервер возвращает статистику, описания или нативный пакет объекта
- **THEN** клиент обрабатывает ответ с контролем лимитов профиля
- **AND** декодирует нативный пакет в файл до разбора контейнера

### Requirement: Имена класса в фильтре поиска

Фильтр класса CLI и MCP SHALL принимать имя класса XML и имя того же класса в хранилище, разрешая их в один UUID через карту схемы.

#### Scenario: Поиск последовательностей

- **WHEN** поиск получает класс Sequence или Sequences
- **THEN** запрос использует один и тот же UUID класса последовательности

### Requirement: Read exact source of one current module

CRS SHALL expose `modules.read` through the CLI and MCP for the exact existing
module route of a current object. It SHALL read the verified object descriptor,
body, and selected module stream without invoking ibcmd-rs or loading a full CF.
For managed forms the module SHALL be read from its native stream without the
layout XML. The result SHALL identify the object, repository and stream version
and return the SHA-256 of UTF-8 BSL without a BOM and with original line endings.

#### Scenario: Read a managed-form module despite unavailable layout export

- **WHEN** a caller supplies the UUID of an existing managed form and `Ext/Form/Module.bsl`
- **THEN** the read returns the verified BSL and hash required by `modules.prepare`

#### Scenario: Save a verified source for editing

- **WHEN** a caller requests a new `output_file`
- **THEN** CRS saves the exact source bytes there and refuses to replace an existing file

#### Scenario: The object or repository version changes during the read

- **WHEN** a version or descriptor check no longer matches the original snapshot
- **THEN** CRS rejects the read without publishing source text or a file

### Requirement: Read extension repository descriptors with complete versions

Python SHALL validate repository source metadata revisions 5 and 6. For revision 6 it SHALL compare the full 20-byte version with the live or historical descriptor and request streams using the full token from the source snapshot.

#### Scenario: An extension object owns external streams

- **WHEN** a caller reads a current or historical object with revision 6 metadata
- **THEN** the complete Base64 versions are decoded and verified as 20-byte values
- **AND** matching external streams are requested by their exact versions and checked against the selected snapshot

#### Scenario: The final four bytes differ

- **WHEN** the server descriptor and the revision 6 metadata have different final version bytes
- **THEN** Python rejects the inconsistent snapshot

#### Scenario: A revision 5 configuration is read

- **WHEN** the existing UUID-based protocol provides the object's descriptor
- **THEN** the current UUID representation and compatibility behavior remain available

### Requirement: Reuse descriptors within a pinned repository read

For an addressed source read on a platform without a selected statistics
reply, CRS SHALL reuse the initial statistics for the requested objects and
retrieve a version descriptor reply at most once per version in that read.
CRS SHALL verify the final status of all requested objects and the pinned
repository revision before returning the source snapshots.

#### Scenario: An ancestor belongs to the same repository version

- **WHEN** a managed form and its owner are selected sequentially and both descriptors belong to the same version
- **THEN** CRS selects their descriptions from one version reply and verifies both snapshots

#### Scenario: A requested object changes during the read

- **WHEN** a requested object appears, disappears, or changes version during collection, or the repository head changes
- **THEN** CRS rejects the source read before preparing a packet

#### Scenario: A new addressed request uses another repository state

- **WHEN** a caller starts a different source read
- **THEN** CRS obtains fresh statistics and descriptors for that read

### Requirement: Чтение шаблона корневых коллекций без полного графа

CRS SHALL возвращать в CLI и MCP шаблон корневых коллекций в нативном порядке и версию корня из одной согласованной версии хранилища. CRS SHALL читать только тело корня без потоков, полного графа и полной версии. Проверка класса и принадлежности регистраций SHALL использовать независимые данные об объектах.

#### Scenario: Опубликован индекс той же версии

- **WHEN** контрольная сумма индекса, поколение, хранилище, версия, платформа, UUID и токены корня подтверждены
- **THEN** CRS использует индекс принадлежности объектов без чтения CF и получает с сервера описание и тело корня

#### Scenario: Подходящего индекса нет

- **WHEN** индекс отсутствует, устарел или не подтверждён
- **THEN** CRS определяет единственный корень и его прямых детей по согласованным серверным описаниям и сверяет состав с нативным телом

#### Scenario: Данные противоречат друг другу

- **WHEN** UUID корня, класс или принадлежность участника коллекции не подтверждены либо версия изменилась в ходе чтения
- **THEN** CRS не выдаёт шаблон для подготовки

### Requirement: Чтение чисел протокола 8.3.25

CRS SHALL передавать номера версий фильтра истории, позиции и номера версий объектов текстом в запросах чтения 8.3.25. Разбор ответов SHALL поддерживать числовые поля истории, статистики и описаний в виде текста или атрибута без изменения привязки и проверки версий.

#### Scenario: Чтение текущего объекта 8.3.25
- **WHEN** читается история и снимок выбранного объекта через профиль 8.3.25
- **THEN** CRS сохраняет полную версию подключения, читает номер версии, проверяет описание и содержимое снимка и повторно сверяет версию хранилища

#### Scenario: Сохранение других форматов
- **WHEN** формируется запрос чтения 8.3.27 или 8.5.1 либо запрос записи
- **THEN** адаптация числовых полей 8.3.25 к нему не применяется

#### Scenario: Неоднозначный номер
- **WHEN** номер одновременно передан текстом и атрибутом в одном элементе
- **THEN** CRS отклоняет неоднозначный ответ
