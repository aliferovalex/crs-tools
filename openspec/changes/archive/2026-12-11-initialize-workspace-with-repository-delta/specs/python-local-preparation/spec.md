## ADDED Requirements

### Requirement: Initialize a workspace from a version-relative CF refresh

When `workspace.init` uses an existing verified native cache, the CLI and MCP SHALL refresh it with metadata relative to its recorded repository version and export XML from the resulting pinned generation. This SHALL work for full and partial XML baselines. Initialization SHALL report a delta verification failure without falling back to a complete metadata graph.

#### Scenario: An existing native cache is behind the repository

- **WHEN** the current target revision differs from the verified native cache revision
- **THEN** the client uses the existing version-relative refresh and reuses local unchanged records
- **AND** it initializes the XML baseline from that generation without requesting a complete metadata graph or version.

#### Scenario: The workspace already has the current XML baseline

- **WHEN** the existing XML baseline matches the target revision and native generation
- **THEN** the client returns that baseline without requesting metadata or invoking XML export.

#### Scenario: The profile has no native cache generation yet

- **WHEN** the caller runs workspace initialization for the first time
- **THEN** the client initializes the native cache from the repository and exports XML through the existing first-initialization path.

## MODIFIED Requirements

### Requirement: Выборочное файловое обновление CF-кэша

Python SHALL передавать проверенные файловые снимки объектов в выборочное
обновление CF-кэша. Обновление SHALL использовать проверенный состав
хранилища из полного графа либо из локального кэша и дельты метаданных
и SHALL проверять и записывать записи снимков по одной.

#### Scenario: Изменились тело и внешний поток

- **WHEN** снимки соответствуют текущему составу хранилища и плану получения
- **THEN** обновлённый CF содержит подтверждённые тело и потоки
- **AND** сохраняет упакованные байты неизменённых записей

#### Scenario: Повторное чтение объекта в одной сессии

- **WHEN** снимок UUID уже был прочитан для контрольной сверки
- **THEN** обновление кэша может прочитать тот же UUID в этой сессии
- **AND** файлы контрольного чтения и обновления не заменяют друг друга

#### Scenario: Снимок изменился или неполон

- **WHEN** проверка снимка, версии или записи результата не проходит
- **THEN** новое поколение кэша не становится активным
