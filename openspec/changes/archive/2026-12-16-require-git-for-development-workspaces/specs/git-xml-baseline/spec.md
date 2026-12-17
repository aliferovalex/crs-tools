## MODIFIED Requirements

### Requirement: Immutable Git XML baseline
After successful publication a managed partial Git environment SHALL bind its XML baseline to the exact commit, component tree, repository identity, version and inventory. Preparation SHALL verify selected blobs against coverage without reading the current branch or requiring a second XML directory.

#### Scenario: Another component advances
- **WHEN** another commit changes an extension or a configuration file
- **THEN** the previous binding still reads its original bytes and rejects a different tree or digest

#### Scenario: Interrupted publication
- **WHEN** synchronization fails after staging an incremental configuration tree
- **THEN** retry can project that verified tree, preserve unrelated edits and finish binding the published commit without freezing a second XML tree

#### Scenario: Workspace without Git
- **WHEN** Git недоступен
- **THEN** подключение, пользователи, история, метки, поиск, чтение XML и модулей, получение CF и CFE и обновление нативного кэша остаются доступны

### Requirement: Инкрементальное обновление исходников среды
CRS SHALL обновлять исходники управляемой среды по проверенным деревьям Git, сохранять локальные правки при конфликте и отделять обновление среды от разовой подготовки без Git.

#### Scenario: Изменилось одно расширение
- **WHEN** новый коммит меняет часть файлов расширения
- **THEN** остальные файлы остаются на месте, а итоговый индекс соответствует манифесту нового коммита

#### Scenario: Полная выгрузка с Git
- **WHEN** управляемая среда с Git и каталогом исходников получает полную XML-выгрузку
- **THEN** CRS проверяет исходный отпечаток по закреплённому дереву и обходится без отдельного XML-снимка в кэше

#### Scenario: Обновление прервано
- **WHEN** пользователь повторяет частично выполненную замену
- **THEN** CRS заменяет только файлы, соответствующие исходному или ожидаемому содержимому из журнала
