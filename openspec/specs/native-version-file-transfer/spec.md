# native-version-file-transfer Specification

## Purpose

Определяет потоковую загрузку полных версий хранилища в проверенный нативный
контейнер с ограниченным потреблением памяти и контролем места на диске.

## Requirements

### Requirement: Полная версия автоматически обрабатывается на диске

Для запроса полной версии CRS SHALL декодировать XML и base64 блоками в
файл на целевом томе. CRS MUST проверять доступное место и соблюдать
явно заданные лимиты транспорта и контейнера. CRS MUST сохранять проверку
целостности XML, транспортной рамки и нативного контейнера.

#### Scenario: Сервер отправляет крупный или chunked ответ

- **WHEN** скачивается полная версия и параметры размера профиля отсутствуют
- **THEN** стандартные пороги обработки в памяти не ограничивают файловую загрузку
- **AND** CRS публикует проверенный двоичный контейнер после завершения одного запроса

#### Scenario: Диск заполняется при декодировании

- **WHEN** свободного места недостаточно для очередной записи
- **THEN** CRS сообщает о нехватке места и удаляет незавершённый файл

### Requirement: Первый CF собирается из проверенных нативных записей по одной

Начальная сборка CF SHALL проверять размеры и SHA-256 отдельных записей
нативного контейнера и SHALL записывать и проверять результат по одной записи.

#### Scenario: Сборка первого CF из файла версии

- **WHEN** снимок полной версии соответствует контексту хранилища
- **THEN** CF содержит те же нативные тела, потоки и их версии
- **AND** сборщик не удерживает полный распакованный образ

#### Scenario: Повреждение после первого чтения

- **WHEN** исходная запись изменилась или результат записи отличается от ожидаемого
- **THEN** активное поколение не публикуется

### Requirement: Общие размеры файлового кэша учитывают явные лимиты

CRS SHALL применять только явно заданные общие лимиты CF, нативного контейнера
и декодированного образа при файловой сборке и проверке кэша по записям,
при файловом выборочном обновлении и создании файла полного источника.
CRS MUST сохранять ограничения отдельной записи и путей обработки в памяти.

#### Scenario: Общий размер превышает стандартный порог обработки в памяти

- **WHEN** есть место на диске и явно заданные пределы соблюдены
- **THEN** файловый путь может собрать и использовать поколение кэша

#### Scenario: Явный предел или нехватка места

- **WHEN** файловая операция превышает лимит профиля или доступное место
- **THEN** операция завершается без публикации нового поколения или файла источника

### Requirement: Verify historical CF version identity before publication

Historical CF export SHALL accept an optional expected committed version UUID and confirm the selected version's identity before publishing the new local file.

#### Scenario: A selected version number now identifies another revision

- **WHEN** the caller supplies an expected UUID and the target version number is absent or points to a different revision
- **THEN** the export returns `history_changed` without requesting an archive or creating the target file

#### Scenario: The version identity changes during transfer

- **WHEN** the selected version is replaced or removed during archive transfer or local compilation of the CF container
- **THEN** the export returns `history_changed` and leaves the target path uncreated

### Requirement: Stream unchanged packed records during CF replacement

The file-backed CF replacement SHALL write unchanged packed members in bounded chunks directly from the source container. It SHALL verify their declared sizes and packed digests and validate the finished target, without requiring a separate temporary file for each unchanged payload.

#### Scenario: An incremental update retains many existing records

- **WHEN** only a subset of records in a large CF must change
- **THEN** the unchanged packed records are streamed to the new container
- **AND** an unexpected source proof, record size, or finished target digest rejects that replacement

### Requirement: Стандартные бюджеты для крупных конфигураций

CRS SHALL использовать без переопределения 8 ГиБ для сообщений и декодированного образа, 4 ГиБ для контейнера, отдельной записи, CF, файла выгрузки и пакета, 16 ГиБ для суммарной выгрузки, 262144 файла и 16 МиБ для модуля. Предел адресного контекста SHALL оставаться 256 тел.

#### Scenario: Крупная корректная нативная запись
- **WHEN** размер распакованной записи превышает 16 МиБ и укладывается в стандартный бюджет
- **THEN** CRS читает запись с проверкой целостности и не требует отдельной настройки

#### Scenario: Ограниченный профиль
- **WHEN** задан явный меньший лимит
- **THEN** CRS применяет этот лимит только в выбранной области и восстанавливает прежнее значение после её завершения

#### Scenario: Потоковая передача полной версии
- **WHEN** полная версия декодируется в файл без явных ограничений транспорта и контейнера
- **THEN** CRS сохраняет автоматическую файловую обработку, контроль места и проверку целостности без наложения бюджетов маршрута в памяти
