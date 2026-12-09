## MODIFIED Requirements

### Requirement: Чтение XML и BSL через Python

CLI и MCP SHALL выполнять `objects.read` с `format="xml"` на Python и
преобразовывать содержимое выбранного объекта через ibcmd-rs.

#### Scenario: XML и модуль формы

- **WHEN** пользователь читает поддерживаемую форму по UUID
- **THEN** клиент возвращает описание, версию, нативное содержимое и принадлежащие форме файлы XML и BSL
- **AND** OneScript не требуется

#### Scenario: Адресный контекст

- **WHEN** пользователь включает `scoped`
- **THEN** клиент запрашивает тела зависимостей и только нужные для разрешения значений внешние потоки
- **AND** использует служебный граф для крупного набора кандидатов без запроса полного CF

#### Scenario: Только декларация

- **WHEN** пользователь включает `declaration_only`
- **THEN** клиент возвращает XML-декларацию объекта без нативного результата
- **AND** при необходимости читает потоки, определяющие значения самой декларации

#### Scenario: Недоступное представление

- **WHEN** ibcmd-rs не может преобразовать снимок либо превышен бюджет контекста
- **THEN** клиент возвращает `representation.status=unavailable`
- **AND** сохраняет проверенное нативное содержимое, если оно входит в ответ

#### Scenario: Изменение версии хранилища

- **WHEN** версия хранилища меняется при получении снимков или графа
- **THEN** клиент отклоняет весь результат чтения

## ADDED Requirements

### Requirement: Resolve predefined dependencies in current XML reads

Current XML reads SHALL provide the verified native context needed to render
typed predefined values in a declaration, managed form or flowchart. Scoped
reads SHALL fetch only needed dependency streams from the pinned version.

#### Scenario: Read a managed form or route for addressed editing

- **WHEN** a scoped XML read encounters a typed predefined value in a form or route
- **THEN** the result returns the qualified name in the whole resource
- **AND** the dependency stream is used as context and is absent from the returned files

#### Scenario: Read only a declaration with a predefined default

- **WHEN** the declaration uses a named predefined value requiring a stream
- **THEN** the result returns the declaration with the resolved name
- **AND** only the verified supporting stream can be loaded in addition to object bodies

#### Scenario: Read a whole XML representation

- **WHEN** an ordinary XML read requests a resource whose native values identify extra dependencies
- **THEN** the context includes required providers from the pinned version
- **AND** the existing output scope and budget are preserved
