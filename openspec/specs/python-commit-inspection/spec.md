# python-commit-inspection Specification

## Purpose

Проверять готовность артефакта помещения и наблюдать состояние попытки
через Python в CLI и MCP, сохраняя контракт одобряемого плана.

## Requirements

### Requirement: Проверка готовности пакета на Python

CLI и MCP SHALL выполнять `changes.plan` и наблюдение
`changes.status` через Python с тем же контрактом артефактов и плана.

#### Scenario: План без OneScript

- **WHEN** пользователь строит план из запечатанного локального пакета
- **THEN** Python сверяет привязку, права, исходные версии и захваты
- **AND** возвращает хеш плана без записи в хранилище

#### Scenario: Конфликт

- **WHEN** версия, захват, права или состав источников несовместимы с пакетом
- **THEN** план не получает признак готовности

#### Scenario: Чтение версии конфигурации и меток

- **WHEN** пакет требует вычисления версии конфигурации или проверки метки
- **THEN** клиент читает версию из нативных данных и проверяет метки истории
- **AND** сохраняет формат захватов и дат, ожидаемый исполнителем плана

#### Scenario: Статус попытки

- **WHEN** пользователь запрашивает статус помещения
- **THEN** клиент возвращает локальное состояние попытки и доступные наблюдения
- **AND** не отправляет запросов захвата, помещения или повтора

### Requirement: Нативное наблюдение после неполного подтверждения помещения

`changes.status` SHALL повторно использовать общий нативный проверяющий проход, когда локальная попытка дошла до отправки, прежнее подтверждение содержимого отсутствует и текущие дескрипторы и удаления совпадают с одним результатом пакета. Клиент SHALL сверять все ожидаемые объекты в одной наблюдаемой версии.

#### Scenario: Потерян ответ группового помещения

- **WHEN** снимок подтверждает целевые дескрипторы и отсутствие удалённых UUID, а чтение нативных данных полностью совпадает с утверждённым пакетом
- **THEN** `observed.postconditions.native_readback.status` равно `verified`
- **AND** статус сохраняет исходный результат попытки, захваты и историю её запросов записи

#### Scenario: Содержимое отличается или чтение недоступно

- **WHEN** дескрипторы совпали, но проверка нативного тела, состава или данных потоков дала расхождение либо чтение невозможно
- **THEN** нативное наблюдение имеет статус `mismatch` либо `unavailable`
- **AND** совпадение дескрипторов не считается подтверждением содержимого

#### Scenario: Удалённый объект остался или содержимое уже подтверждено

- **WHEN** хотя бы один дескриптор или условие удаления расходится с пакетом либо результат уже подтверждён
- **THEN** статус не запрашивает дополнительный нативный снимок

### Requirement: Версия изменённого корня читается из файла пакета
Python SHALL использовать общий файловый читатель Version для прямого
и утверждённого помещения, когда корень входит в пакет и Version ещё
требуется вычислить.

#### Scenario: В пакете есть корень и большие соседние записи
- **WHEN** пакет с изменённым корнем передан файлом
- **THEN** читатель проверяет структуру пакета, нативный индекс и контрольные суммы
- **AND** возвращает точное Version корня, включая пустую строку, без загрузки пакета целиком в память

#### Scenario: Пакет оборван, имеет лишние данные или превышает лимит
- **WHEN** повреждена упаковка, размер секции или контрольная сумма либо превышен явно заданный лимит
- **THEN** вычисление Version завершается ошибкой до отправки помещения

### Requirement: Сверка целевого доказательства до захвата

CRS SHALL отклонить подготовленный пакет, если ожидаемое описание или путь расходится с целевым описанием либо доказательство о дочерней коллекции расходится с нативным телом пакета.

#### Scenario: В доказательстве осталось прежнее имя объекта

- **WHEN** у переименованного объекта в доказательстве остался прежний служебный дескриптор
- **THEN** предварительная проверка сообщает расхождение до захвата и помещения

#### Scenario: Доказательство пропускает существующих детей

- **WHEN** у тела объекта в пакете есть нативная коллекция, которую доказательство считает пустой
- **THEN** предварительная проверка сообщает расхождение до захвата и помещения

### Requirement: Проверка версий активных потоков до захвата

CRS SHALL сверять список активных потоков файла пакета с externals и сравнивать версии активных потоков с нативным заголовком. Для исходных метаданных ревизии 6 версия SHALL равняться SHA-1 упакованных байтов, проверенному нативным индексом. Если DTO не содержит исходной ревизии и версия активного потока не совпадает с SHA-1, CRS SHALL подтверждать допустимость старого токена адресным чтением метаданных исходного объекта или существующего владельца при создании.

#### Scenario: Ошибочный пакет ревизии 6 без указания ревизии в DTO

- **WHEN** заголовок пакета и externals содержат одинаковый токен старого формата, но исходный нативный снимок имеет ревизию 6
- **THEN** проверка сообщает ошибку версии потока до захвата, даже если итоговый текст модуля соответствует доказательству

#### Scenario: Допустимый старый формат

- **WHEN** исходный снимок подтверждает ревизию 5 и версия активного потока имеет форму старого токена
- **THEN** CRS продолжает штатную проверку плана

#### Scenario: Версия externals не совпадает с заголовком или полезной нагрузкой

- **WHEN** externals либо нативный заголовок расходится с фактически записанным потоком ревизии 6
- **THEN** предварительная проверка отклоняет пакет до захвата

### Requirement: Resolve configuration version from a registered extension root

When a packet leaves the configuration root unchanged, CRS SHALL resolve
the configuration version from its verified native snapshot. For a known
extension property envelope with a counted registration block, it SHALL
validate the common identity, registration count, UUID pairs and terminator
before reading the string version.

#### Scenario: An extension module is ready for placement

- **WHEN** a module-only packet uses a valid extension root with a counted registration block
- **THEN** the placement plan records the version string from the native root through the ordinary inspection path

#### Scenario: The root identity or registration block does not match

- **WHEN** the root UUID, common identity, registration block, or version type is invalid
- **THEN** CRS rejects the inspection before issuing an approved plan

### Requirement: Validate counted registrations when there are no pairs

For a verified property envelope that supports a counted extension
registration block, CRS SHALL use the registration marker to require the
count and terminator checks even when the common block has nine fields.

#### Scenario: An extension starts with no registrations

- **WHEN** a common block has the registration marker, a zero count and a valid terminator
- **THEN** CRS accepts the block and continues to verify the identity and version

#### Scenario: All pairs are missing from a counted block

- **WHEN** a common block has the registration marker and no pairs but declares a positive count
- **THEN** `changes.plan` rejects it before producing a ready plan

### Requirement: Bind reviewed target metadata to the binary commit header

Strict inspection SHALL verify that the binary object header agrees with the reviewed target description and stable metadata proof before contacting the repository.

#### Scenario: An approved description and proof agree while the binary header differs

- **WHEN** a written object's identity, position, version token, service descriptor, feature UUIDs or relations differ from their reviewed values
- **THEN** strict inspection SHALL identify the object and field and stop before acquiring captures
- **AND** the repository-assigned own version SHALL remain a readback expectation

### Requirement: Verify written packet content before capture

Strict commit inspection SHALL compare the native packet's written object inventory with the reviewed writes. It SHALL compare the SHA-256 of every decoded object body and every supplied active stream with the existing readback evidence before capture. The check SHALL use bounded, individual record reads and SHALL preserve the independent validation of packed stream versions.

#### Scenario: An object body or an active stream differs from the reviewed content

- **WHEN** a packet header and its packed stream versions match the reviewed values
- **AND** a written body or active stream has a different decoded SHA-256 from the review
- **THEN** local inspection SHALL report the object and field, including the stream key when applicable, before opening the repository session for planning
- **AND** the same mismatch SHALL prevent capture during commit execution

#### Scenario: The native packet has a different set of written objects

- **WHEN** the payload contains an extra object record or lacks a reviewed written record
- **THEN** strict inspection SHALL reject the packet before capture

#### Scenario: A stream is retained by version

- **WHEN** a stream is reviewed as retained and has no payload in the packet
- **THEN** strict inspection SHALL verify the retained native version against the packet header and externals and accept its absence from the payload
- **AND** strict inspection SHALL avoid requesting the retained stream content
- **AND** post-placement readback SHALL still verify the repository result

### Requirement: Check the target graph and reviewed removals before capture

Strict inspection SHALL verify the binary graph's target descriptors, parent map and object presence against the reviewed request and removals. It SHALL preserve the graph entries for verified unchanged forms intentionally omitted from the request.

#### Scenario: An object record agrees with the plan and the graph does not

- **WHEN** a graph descriptor or parent binding differs from the reviewed data
- **THEN** inspection SHALL report the object and field and stop before capture

#### Scenario: The graph marks an unexpected object as absent

- **WHEN** an absent UUID is not approved for removal or a reviewed removal is missing from the presence map
- **THEN** inspection SHALL report the UUID and stop before capture

#### Scenario: A retained form is present only in the graph

- **WHEN** the approved packet declares verified implicit form retention
- **THEN** inspection SHALL expect its graph descriptor without requiring a request entry or a written record

### Requirement: Check graph bindings and operation markers before capture

Strict inspection SHALL verify the graph's features, relations, stored children and external versions for each written object against its verified binary header. It SHALL also verify the written and requested-only operation markers and the removal flag.

#### Scenario: An object header agrees with the plan and a graph binding differs

- **WHEN** a graph row is missing, extra or differs from the verified header field
- **THEN** inspection SHALL report the object and field before capture

#### Scenario: A language is retained in the request only

- **WHEN** the approved packet declares verified requested-only language retention
- **THEN** the graph SHALL include that language among the operation markers
- **AND** inspection SHALL accept the absence of a written header and written-header graph rows for that language

#### Scenario: The graph indicates deletion

- **WHEN** the removal flag differs from the approved list of removals
- **THEN** inspection SHALL reject the packet before capture

### Requirement: Проверка старых хешей сохраняемых потоков

Если старое доказательство содержит хеш содержимого сохраняемого потока,
CRS SHALL сверить его нативную версию и SHA-256 распакованных байтов
по адресному снимку исходного объекта на версии хранилища из плана.
Сверка SHALL выполняться при планировании и повторно перед захватом.

#### Scenario: Старое доказательство содержит неверный хеш сохраняемого потока

- **WHEN** поток не входит в полезную нагрузку пакета и в externals помечен как сохраняемый
- **AND** проверенный исходный снимок содержит другой SHA-256 распакованных байтов
- **THEN** CRS сообщает UUID объекта, поле `stream_sha256` и имя потока при планировании
- **AND** повторная проверка утверждённого плана прекращает попытку до захвата и отправки

#### Scenario: Старое доказательство подтверждается по источнику

- **WHEN** исходный снимок содержит ту же версию и содержимое сохраняемого потока
- **THEN** CRS продолжает штатную проверку без загрузки остальных потоков

### Requirement: Сверка исходного содержимого записей вне пакета

Строгая проверка SHALL сверять хеш тела и полный набор версий внешних потоков
для форм и языков, объявленных сохраняемыми в доказательствах пакета.
CRS SHALL использовать адресные снимки на исходной ревизии при планировании
и повторно перед захватом. Проверка SHALL читать тела и заголовки,
используя версии сохранённых потоков из заголовков.

#### Scenario: Владелец неизменённой формы переименован

- **WHEN** форма сохраняется, а утверждённое доказательство содержит её будущий служебный путь
- **THEN** CRS сверяет исходный путь по старому имени владельца и проверяет тело, привязку и версии потоков

#### Scenario: Язык меняет только позицию

- **WHEN** язык указан только среди запрошенных записей с доказательством сохранения содержимого
- **THEN** CRS сверяет токены и номера дескриптора, хеш тела и набор версий потоков на исходной ревизии

#### Scenario: Содержимое исходного снимка отличается

- **WHEN** исходный снимок расходится с доказательством
- **THEN** CRS сообщает UUID объекта, поле и при наличии имя потока и прекращает попытку до захвата и отправки

### Requirement: Сверка версии сохраняемого потока по исходному объекту

При планировании и повторно перед захватом строгая проверка SHALL подтверждать
наличие сохраняемого потока и совпадение полного нативного токена по заголовку
адресного снимка исходного объекта на версии хранилища из плана. CRS SHALL
запрашивать байты потока, только если доказательство содержит хеш содержимого.

#### Scenario: Поток сохраняется по версии

- **WHEN** поток отсутствует в полезной нагрузке пакета и в externals помечен как сохраняемый
- **THEN** CRS сверяет его наличие и версию по заголовку исходного объекта

#### Scenario: Исходный заголовок расходится с ожидаемым

- **WHEN** исходный заголовок опускает сохраняемый поток или содержит другой токен версии
- **THEN** CRS сообщает UUID объекта, поле и имя потока до захвата и отправки

### Requirement: Prepared descriptors and approved operation scope agree before submission
For locally prepared CF and CFE changes the system SHALL check source identity boundaries and require a unique request entry matching each written descriptor on its wire fields. The plan SHALL derive its object and capture scope from the same prepared artifact. Before recording a new attempt the executor SHALL verify this projection against the approved plan.

#### Scenario: A request repeats a UUID or contradicts a written descriptor
- **WHEN** a request contains duplicate object identifiers, omits a written target or differs on class, parent, owner, name, position or either version token
- **THEN** preparation and strict inspection reject the inconsistent request before repository access

#### Scenario: Context and independent proof scopes
- **WHEN** a request carries unchanged context or verified position-only languages, a form is retained only in the graph or a removed object is absent from the request
- **THEN** the system preserves the independent write, removal, request and capture scopes and checks the corresponding proofs

#### Scenario: Reviewed fields do not match the sealed prepared packet
- **WHEN** the approved list of sources, captures, changes, retained language requests, source revision, partial baseline effect or removals differs from the prepared artifact
- **THEN** the submission fails locally before recording a new attempt or acquiring captures
