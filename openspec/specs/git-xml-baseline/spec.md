# git-xml-baseline Specification

## Purpose

Use the exact published Git revision as the immutable XML source for managed partial workspaces. Keep preparation independent of branch movements, local task edits and duplicate snapshot directories.

## Requirements

### Requirement: Immutable Git XML baseline
After successful publication a managed partial Git environment SHALL bind its XML baseline to the exact commit, component tree, repository identity, version and inventory. Preparation SHALL verify selected blobs against coverage without reading the current branch or requiring a second XML directory.

#### Scenario: Another component advances
- **WHEN** another commit changes an extension or a configuration file
- **THEN** the previous binding still reads its original bytes and rejects a different tree or digest

#### Scenario: Interrupted publication
- **WHEN** synchronization fails after staging an incremental configuration tree
- **THEN** retry can project that verified tree, preserve unrelated edits and finish binding the published commit without freezing a second XML tree

#### Scenario: Workspace without Git
- **WHEN** a filesystem baseline is updated
- **THEN** its existing snapshot and verification rules remain in effect

### Requirement: Инкрементальное обновление исходников среды
CRS SHALL обновлять исходники управляемой среды по проверенным деревьям Git, сохранять локальные правки при конфликте и поддерживать файловые основы без Git.

#### Scenario: Изменилось одно расширение
- **WHEN** новый коммит меняет часть файлов расширения
- **THEN** остальные файлы остаются на месте, а итоговый индекс соответствует манифесту нового коммита

#### Scenario: Полная выгрузка с Git
- **WHEN** управляемая среда с Git и каталогом исходников получает полную XML-выгрузку
- **THEN** CRS проверяет исходный отпечаток по закреплённому дереву и обходится без отдельного XML-снимка в кэше

#### Scenario: Обновление прервано
- **WHEN** пользователь повторяет частично выполненную замену
- **THEN** CRS заменяет только файлы, соответствующие исходному или ожидаемому содержимому из журнала

### Requirement: Привязка общего индекса анализа к публикации
CRS SHALL связывать проверенный общий индекс основной конфигурации с точным коммитом среды и деревом основной конфигурации. При несовпадении привязки индекс не должен считаться актуальным для анализа задачи.

#### Scenario: Изменилось только расширение
- **WHEN** опубликован новый коммит с прежней основной конфигурацией и проверенной базой анализа
- **THEN** привязка обновляется без перестроения индекса основной конфигурации

#### Scenario: Анализ правок задачи
- **WHEN** задача сравнивается с актуальной средой
- **THEN** результат позволяет применить добавления, замены и исключения к общей основе без индексации рабочей копии

#### Scenario: Задача отстала
- **WHEN** основа задачи не совпадает с коммитом среды
- **THEN** результат не разрешает совместное использование текущего индекса и различий задачи

### Requirement: Адресное обновление модулей существующего расширения

CRS SHALL использовать доказанную разницу двух версий расширения для обновления модулей и служебной описи Git без полной выгрузки при неизменном составе.

#### Scenario: Правка модулей существующего владельца
- **WHEN** прежний компонент принадлежит тому же хранилищу и подтверждены обе версии, неизменность тел, состава и служебных данных, исходные файлы и хеши упакованных потоков
- **THEN** синхронизация заменяет только модули и проверенные версии служебной описи
- **AND** дерево совпадает с полной выгрузкой Конфигуратора

#### Scenario: Изменение за пределами модулей
- **WHEN** невозможно подтвердить эквивалентность адресной проекции, например при изменении макета формы
- **THEN** используется проверенная полная выгрузка без частичной публикации
- **AND** смена версии хранилища во время чтения блокирует публикацию
