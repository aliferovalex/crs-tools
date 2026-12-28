# Покрытие CFE

<!-- Генератор: python tools/build_commit_coverage.py. Источник: docs/coverage/evidence.json -->

[Обзор и обозначения](../commit-coverage.md) · [CF](configuration.md) · [CFE](extensions.md) · [Механизмы](mechanisms.md) · [Реестр](evidence.json)

Правка относится к телу объекта. Имя означает переименование с прежним UUID. Ресурс — внешний поток, включая BSL. Порядок проверяется при неизменном составе. Отметка относится только к примеру по ссылке.

[Собственные](#собственные-объекты-cfe) · [Заимствованные](#заимствованные-объекты-cfe)

Столбец «Платформа» показывает документированные условия. Прочерк означает, что условие отдельно не классифицировано. Для корня указаны операции над самим расширением.

¹ Для ботов и WebSocket-клиентов заявлена версия 8.5.5. Отказ для 8.5.1.1529 ограничен условиями опыта. [Подробности](../research/coverage-classes.md#возможности-платформы-для-cfe).

## Собственные объекты CFE

### Корень и верхний уровень

| Класс | Платформа | Создание | Правка | Имя | Удаление | Ресурс | Замена UUID | Порядок |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `Configuration` | — | [н/п](../research/coverage-classes.md#configuration) | [П](../research/coverage-observations.md#оформление-и-права-cfe) | — | [н/п](../research/coverage-classes.md#configuration) | — | — | [П](../research/coverage-observations.md#подсистемы-cfe) |
| `Language` | — | [П](../research/coverage-observations.md#языки-и-нумераторы-cfe) | [П](../research/coverage-observations.md#языки-и-нумераторы-cfe) | — | [П](../research/coverage-observations.md#языки-и-нумераторы-cfe) | — | [П](../research/coverage-adoption.md#case-029) | [С](../research/coverage-observations.md#языки-и-нумераторы-cfe) [П](../research/coverage-observations.md#языки-и-нумераторы-cfe) [К](../research/coverage-rules.md#как-переносить-результаты-на-новые-сценарии) |
| `Subsystem` | — | [П](../research/coverage-observations.md#подсистемы-cfe) | [П](../research/coverage-observations.md#подсистемы-cfe) | [П](../research/coverage-forms.md#case-191) | [П](../research/coverage-observations.md#подсистемы-cfe) | [П](../research/coverage-observations.md#подсистемы-cfe) | — | [П](../research/coverage-observations.md#подсистемы-cfe) |
| `StyleItem` | — | [П](../research/coverage-observations.md#оформление-и-права-cfe) | [П](../research/coverage-observations.md#оформление-и-права-cfe) | — | [П](../research/coverage-observations.md#оформление-и-права-cfe) | — | — | — |
| `Style` | — | [П](../research/coverage-classes.md#style) | — | — | [П](../research/coverage-classes.md#style) | [П](../research/coverage-classes.md#style) | — | — |
| `CommonPicture` | — | [П](../research/coverage-observations.md#оформление-и-права-cfe) | [П](../research/coverage-observations.md#оформление-и-права-cfe) | [П](../research/coverage-classes.md#commonpicture) | [П](../research/coverage-observations.md#оформление-и-права-cfe) | [П](../research/coverage-observations.md#оформление-и-права-cfe) | — | — |
| `Interface` | — | — | — | — | — | — | — | — |
| `SessionParameter` | — | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | — | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | — | — | — |
| `Role` | — | [П](../research/coverage-observations.md#оформление-и-права-cfe) | — | [П](../research/coverage-forms.md#case-190) | [П](../research/coverage-observations.md#оформление-и-права-cfe) | [П](../research/coverage-forms.md#case-190) | — | — |
| `CommonTemplate` | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-relations.md#case-090) | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-relations.md#case-090) | — | — |
| `FilterCriterion` | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | — |
| `CommonModule` | — | [П](../research/coverage-observations.md#адресные-снимки-и-компиляция) | [П](../research/coverage-observations.md#адресные-снимки-и-компиляция) | [П](../research/coverage-forms.md#case-190) | [П](../research/coverage-observations.md#адресные-снимки-и-компиляция) | [П](../research/coverage-observations.md#адресные-снимки-и-компиляция) | [П](../research/coverage-forms.md#case-192) | [П](../research/coverage-observations.md#подсистемы-cfe) |
| `CommonAttribute` | — | [П](../research/coverage-classes.md#commonattribute) | [П](../research/coverage-classes.md#commonattribute) | — | [П](../research/coverage-classes.md#commonattribute) | — | — | — |
| `ExchangePlan` | [да](../research/coverage-classes.md#возможности-платформы-для-cfe) | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | — |
| `XDTOPackage` | — | [П](../research/coverage-classes.md#xdtopackage) | — | — | [П](../research/coverage-classes.md#xdtopackage) | — | — | — |
| `WebService` | — | [П](../research/coverage-classes.md#webservice) | [П](../research/coverage-classes.md#webservice) | — | [П](../research/coverage-classes.md#webservice) | — | — | — |
| `HTTPService` | — | [П](../research/coverage-classes.md#httpservice) | [П](../research/coverage-classes.md#httpservice) | [П](../research/coverage-classes.md#httpservice) | [П](../research/coverage-classes.md#httpservice) | [П](../research/coverage-classes.md#httpservice) | — | — |
| `WSReference` | — | [П](../research/coverage-classes.md#wsreference) | [П](../research/coverage-classes.md#wsreference) | [П](../research/coverage-classes.md#wsreference) | [П](../research/coverage-classes.md#wsreference) | [П](../research/coverage-routes.md#ссылки-и-ресурсы) | — | — |
| `EventSubscription` | — | [П](../research/coverage-classes.md#eventsubscription) | — | — | [П](../research/coverage-classes.md#eventsubscription) | — | — | — |
| `ScheduledJob` | — | [П](../research/coverage-classes.md#scheduledjob) | — | — | [П](../research/coverage-classes.md#scheduledjob) | [П](../research/coverage-classes.md#scheduledjob) | — | — |
| `SettingsStorage` | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | — |
| `FunctionalOption` | — | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | — | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | — | — | — |
| `FunctionalOptionsParameter` | — | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | — | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | — | — | — |
| `DefinedType` | [режим > 8.3.19](../research/coverage-classes.md#возможности-платформы-для-cfe) | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | — | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | — | — | — |
| `CommonCommand` | — | [П](../research/coverage-observations.md#команды-cfe) | [П](../research/coverage-observations.md#команды-cfe) | — | [П](../research/coverage-observations.md#команды-cfe) | [П](../research/coverage-observations.md#команды-cfe) | — | — |
| `CommandGroup` | — | [П](../research/coverage-observations.md#команды-cfe) | [П](../research/coverage-observations.md#команды-cfe) | — | [П](../research/coverage-observations.md#команды-cfe) | — | — | — |
| `Constant` | — | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | — | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | — | — | — |
| `CommonForm` | — | [П](../research/coverage-observations.md#общая-форма-cfe) | [П](../research/coverage-observations.md#адресные-снимки-и-компиляция) | [П](../research/coverage-forms.md#case-188) | [П](../research/coverage-observations.md#общая-форма-cfe) | [С](../research/coverage-observations.md#общая-форма-cfe) [П](../research/coverage-observations.md#общая-форма-cfe) | — | [П](../research/coverage-observations.md#подсистемы-cfe) |
| `Catalog` | [да](../research/coverage-classes.md#возможности-платформы-для-cfe) | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-rules.md#поля-владельцев-и-связи) | — | — |
| `Document` | [да](../research/coverage-classes.md#возможности-платформы-для-cfe) | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | [П](../research/coverage-forms.md#case-189) | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | — |
| `DocumentNumerator` | — | [П](../research/coverage-observations.md#языки-и-нумераторы-cfe) | [П](../research/coverage-observations.md#языки-и-нумераторы-cfe) | — | [П](../research/coverage-observations.md#языки-и-нумераторы-cfe) | — | — | — |
| `Sequence` | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | — |
| `DocumentJournal` | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | — |
| `Enum` | — | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | [П](../research/coverage-classes.md#enum) | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | — | — | — |
| `Report` | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-forms.md#case-189) | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [С](../research/coverage-observations.md#два-модуля-отчёта-cfe) [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — |
| `DataProcessor` | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — |
| `InformationRegister` | [да](../research/coverage-classes.md#возможности-платформы-для-cfe) | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | — |
| `AccumulationRegister` | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | — |
| `ChartOfCharacteristicTypes` | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-rules.md#поля-владельцев-и-связи) | — | — |
| `ChartOfAccounts` | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-rules.md#поля-владельцев-и-связи) | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-rules.md#поля-владельцев-и-связи) | — | — |
| `AccountingRegister` | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | — |
| `ChartOfCalculationTypes` | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-rules.md#поля-владельцев-и-связи) | — | — |
| `CalculationRegister` | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | [П](../research/coverage-classes.md#recalculation) | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | — |
| `BusinessProcess` | [от 8.3.25](../research/coverage-classes.md#возможности-платформы-для-cfe) | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-formats.md#case-021) | — | — |
| `Task` | [от 8.3.25](../research/coverage-classes.md#возможности-платформы-для-cfe) | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-adoption.md#case-051) | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | — |
| `ExternalDataSource` | [от 8.3.24](../research/coverage-classes.md#возможности-платформы-для-cfe) | [П](../research/coverage-classes.md#externaldatasource) | [П](../research/coverage-classes.md#externaldatasource) | — | [П](../research/coverage-classes.md#externaldatasource) | — | — | — |
| `IntegrationService` | [от 8.3.20](../research/coverage-classes.md#возможности-платформы-для-cfe) | [П](../research/coverage-classes.md#integrationservice) | [П](../research/coverage-classes.md#integrationservice) | — | [П](../research/coverage-classes.md#integrationservice) | [П](../research/coverage-classes.md#integrationservice) | — | — |
| `Bot` | [от 8.5.5¹](../research/coverage-classes.md#возможности-платформы-для-cfe) | [О](../research/coverage-classes.md#возможности-платформы-для-cfe) | — | — | — | — | — | — |
| `WebSocketClient` | [от 8.5.5¹](../research/coverage-classes.md#возможности-платформы-для-cfe) | [О](../research/coverage-classes.md#возможности-платформы-для-cfe) | — | — | — | — | — | — |
| `PaletteColor` | — | [П](../research/coverage-classes.md#palettecolor) | [П](../research/coverage-classes.md#palettecolor) | — | [П](../research/coverage-classes.md#palettecolor) | — | — | — |

### Дочерние и внешние классы

| Класс | Платформа | Создание | Правка | Имя | Удаление | Ресурс | Замена UUID | Порядок |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `AccountingFlag` | — | — | — | — | — | — | — | — |
| `AddressingAttribute` | — | — | — | — | — | — | — | — |
| `Attribute` | — | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | — | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | — | — | — |
| `Column` | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | — | — | — |
| `Command` | — | [П](../research/coverage-observations.md#команды-cfe) | [П](../research/coverage-observations.md#команды-cfe) | [П](../research/coverage-observations.md#команды-cfe) | [П](../research/coverage-observations.md#команды-cfe) | [П](../research/coverage-observations.md#команды-cfe) | — | — |
| `Cube` | — | — | — | — | — | — | — | — |
| `Dimension` | — | [П](../research/coverage-classes.md#dimension) | [П](../research/coverage-classes.md#dimension) | — | [П](../research/coverage-classes.md#dimension) | — | — | — |
| `DimensionTable` | — | — | — | — | — | — | — | — |
| `EnumValue` | — | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | — | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | — | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | [П](../research/coverage-observations.md#настройки-и-типы-cfe) |
| `ExtDimensionAccountingFlag` | — | — | — | — | — | — | — | — |
| `ExternalDataProcessor` | — | [н/п](../research/coverage-classes.md#externaldataprocessor) | [н/п](../research/coverage-classes.md#externaldataprocessor) | [н/п](../research/coverage-classes.md#externaldataprocessor) | [н/п](../research/coverage-classes.md#externaldataprocessor) | [н/п](../research/coverage-classes.md#externaldataprocessor) | [н/п](../research/coverage-classes.md#externaldataprocessor) | [н/п](../research/coverage-classes.md#externaldataprocessor) |
| `ExternalReport` | — | [н/п](../research/coverage-classes.md#externalreport) | [н/п](../research/coverage-classes.md#externalreport) | [н/п](../research/coverage-classes.md#externalreport) | [н/п](../research/coverage-classes.md#externalreport) | [н/п](../research/coverage-classes.md#externalreport) | [н/п](../research/coverage-classes.md#externalreport) | [н/п](../research/coverage-classes.md#externalreport) |
| `Field` | — | — | — | — | — | — | — | — |
| `Form` | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-forms.md#case-185) | [П](../research/coverage-forms.md#case-189) | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-forms.md#case-185) | [П](../research/coverage-forms.md#case-201) | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) |
| `Function` | — | [П](../research/coverage-classes.md#externaldatasource) | [П](../research/coverage-classes.md#externaldatasource) | — | [П](../research/coverage-classes.md#externaldatasource) | — | — | — |
| `IntegrationServiceChannel` | — | [П](../research/coverage-classes.md#integrationservice) | [П](../research/coverage-classes.md#integrationservice) | — | [П](../research/coverage-classes.md#integrationservice) | — | — | — |
| `Method` | — | — | — | — | — | — | — | — |
| `Operation` | — | — | — | — | — | — | — | — |
| `Parameter` | — | — | — | — | — | — | — | — |
| `Recalculation` | — | — | — | [П](../research/coverage-classes.md#recalculation) | — | — | — | — |
| `Resource` | — | — | — | — | — | — | — | — |
| `Table` | — | — | — | — | — | — | — | — |
| `TabularSection` | — | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | — | [П](../research/coverage-observations.md#настройки-и-типы-cfe) | — | — | — |
| `Template` | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-relations.md#case-090) | [П](../research/coverage-forms.md#case-191) | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) | [П](../research/coverage-relations.md#case-090) | — | [П](../research/coverage-observations.md#владельцы-и-формы-cfe) |
| `URLTemplate` | — | — | — | — | — | — | — | — |

### Условия отдельных проверок

- [`Bot` · Создание · О](../research/coverage-classes.md#возможности-платформы-для-cfe) — Проверка применимости на 8.5.1.1529 с режимом 8.3.27 завершилась отказом. Профиль 8.5.5 этим опытом не проверен.
- [`CommonForm` · Ресурс · С](../research/coverage-observations.md#общая-форма-cfe) — Обе правки помещены из полной основы. Версия 3 проверена в Конфигураторе.
- [`CommonForm` · Ресурс · П](../research/coverage-observations.md#общая-форма-cfe) — Без декларации и полного графа проверен локальный пакет обратной правки.
- [`CommonModule` · Создание · П](../research/coverage-observations.md#адресные-снимки-и-компиляция) — Создание и удаление в коллекции корня, изменение тела в смешанном пакете.
- [`CommonModule` · Удаление · П](../research/coverage-observations.md#адресные-снимки-и-компиляция) — Создание и удаление в коллекции корня, изменение тела в смешанном пакете.
- [`CommonModule` · Правка · П](../research/coverage-observations.md#адресные-снимки-и-компиляция) — Создание и удаление в коллекции корня, изменение тела в смешанном пакете.
- [`DataProcessor` · Ресурс · П](../research/coverage-observations.md#владельцы-и-формы-cfe) — Создание с модулями и формой в составе ветки.
- [`Language` · Порядок · К](../research/coverage-rules.md#как-переносить-результаты-на-новые-сценарии) — В нативном запросе неизменённый язык присутствует только в requested.
- [`Language` · Порядок · С](../research/coverage-observations.md#языки-и-нумераторы-cfe) — Проверены позиции, UUID и версии после помещения на отдельной копии. См. протокол исполнения в источнике.
- [`Report` · Ресурс · С](../research/coverage-observations.md#два-модуля-отчёта-cfe) — Проверены оба модуля отчёта, история и обновление в Конфигураторе.
- [`Report` · Ресурс · П](../research/coverage-observations.md#владельцы-и-формы-cfe) — Создание с модулями и формой в составе ветки.
- [`WebSocketClient` · Создание · О](../research/coverage-classes.md#возможности-платформы-для-cfe) — Проверка применимости на 8.5.1.1529 с режимом 8.3.27 завершилась отказом. Профиль 8.5.5 этим опытом не проверен.

## Заимствованные объекты CFE

Снятие удаляет заимствование из расширения. Свои дети — добавление собственных элементов к заимствованному владельцу. Операции над полями проверяйте также у владельца.

### Корень и верхний уровень

| Класс | Платформа | Заимствование | Правка | Имя | Снятие | Ресурс | Свои дети |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `Configuration` | — | [н/п](../research/coverage-classes.md#configuration) | [н/п](../research/coverage-classes.md#configuration) | [н/п](../research/coverage-classes.md#configuration) | [н/п](../research/coverage-classes.md#configuration) | [н/п](../research/coverage-classes.md#configuration) | [н/п](../research/coverage-classes.md#configuration) |
| `Language` | — | [П](../research/coverage-observations.md#языки-и-нумераторы-cfe) | — | — | [П](../research/coverage-observations.md#языки-и-нумераторы-cfe) | — | — |
| `Subsystem` | — | [П](../research/coverage-relations.md#case-087) | [П](../research/coverage-adoption.md#case-068) | — | [П](../research/coverage-relations.md#case-087) | — | [П](../research/coverage-relations.md#case-087) |
| `StyleItem` | — | — | — | — | — | — | — |
| `Style` | — | — | — | — | — | — | — |
| `CommonPicture` | — | — | — | — | — | — | — |
| `Interface` | — | — | — | — | — | — | — |
| `SessionParameter` | — | — | — | — | — | — | — |
| `Role` | — | [П](../research/coverage-observations.md#оформление-и-права-cfe) | — | — | [П](../research/coverage-observations.md#оформление-и-права-cfe) | [П](../research/coverage-observations.md#оформление-и-права-cfe) | — |
| `CommonTemplate` | — | [П](../research/coverage-relations.md#case-100) | — | — | — | [П](../research/coverage-relations.md#case-091) | — |
| `FilterCriterion` | — | [П](../research/coverage-adoption.md#case-065) | — | — | — | [П](../research/coverage-adoption.md#case-065) | — |
| `CommonModule` | — | — | — | — | — | [П](../research/coverage-adoption.md#case-035) | — |
| `CommonAttribute` | — | — | [П](../research/coverage-relations.md#case-113) | — | — | — | — |
| `ExchangePlan` | [да](../research/coverage-classes.md#возможности-платформы-для-cfe) | — | — | — | — | [П](../research/coverage-adoption.md#case-053) | [П](../research/coverage-adoption.md#case-052) |
| `XDTOPackage` | — | [П](../research/coverage-adoption.md#case-063) | — | — | — | [П](../research/coverage-adoption.md#case-063) | — |
| `WebService` | — | — | — | — | — | [П](../research/coverage-adoption.md#case-041) | — |
| `HTTPService` | — | — | — | — | — | [П](../research/coverage-adoption.md#case-041) | — |
| `WSReference` | — | — | — | — | — | — | — |
| `EventSubscription` | — | — | — | — | — | — | — |
| `ScheduledJob` | — | — | — | — | — | — | — |
| `SettingsStorage` | — | [П](../research/coverage-adoption.md#case-065) | — | — | — | [П](../research/coverage-adoption.md#case-065) | — |
| `FunctionalOption` | — | — | — | — | — | — | — |
| `FunctionalOptionsParameter` | — | — | — | — | — | — | — |
| `DefinedType` | — | — | [П](../research/coverage-relations.md#case-112) | — | — | — | — |
| `CommonCommand` | — | [П](../research/coverage-adoption.md#case-066) | — | — | — | [П](../research/coverage-adoption.md#case-066) | — |
| `CommandGroup` | — | — | — | — | — | — | — |
| `Constant` | — | [П](../research/coverage-adoption.md#case-066) [О](../research/coverage-adoption.md#case-066) | — | — | — | [П](../research/coverage-adoption.md#case-066) | — |
| `CommonForm` | — | [П](../research/coverage-forms.md#case-200) | — | — | [П](../research/coverage-forms.md#case-200) | — | [П](../research/coverage-forms.md#case-200) |
| `Catalog` | [да](../research/coverage-classes.md#возможности-платформы-для-cfe) | [П](../research/coverage-relations.md#case-089) | — | — | — | [П](../research/coverage-adoption.md#case-033) | [П](../research/coverage-adoption.md#case-036) |
| `Document` | [да](../research/coverage-classes.md#возможности-платформы-для-cfe) | [П](../research/coverage-relations.md#case-089) | — | — | — | [П](../research/coverage-adoption.md#case-032) | [П](../research/coverage-adoption.md#case-036) |
| `DocumentNumerator` | — | — | — | — | — | — | — |
| `Sequence` | — | [П](../research/coverage-adoption.md#case-066) | — | — | — | [П](../research/coverage-adoption.md#case-066) | — |
| `DocumentJournal` | — | [П](../research/coverage-adoption.md#case-065) | — | — | — | [П](../research/coverage-adoption.md#case-065) | — |
| `Enum` | — | [П](../research/coverage-adoption.md#case-065) | — | — | — | [П](../research/coverage-adoption.md#case-065) | [П](../research/coverage-relations.md#case-118) |
| `Report` | [да](../research/coverage-classes.md#возможности-платформы-для-cfe) | [П](../research/coverage-relations.md#case-102) | [П](../research/coverage-relations.md#case-108) | [П](../research/coverage-relations.md#case-109) [О](../research/coverage-relations.md#case-109) | — | [П](../research/coverage-adoption.md#case-034) | [П](../research/coverage-relations.md#case-114) |
| `DataProcessor` | [да](../research/coverage-classes.md#возможности-платформы-для-cfe) | [П](../research/coverage-relations.md#case-102) | — | — | — | [П](../research/coverage-adoption.md#case-034) | [П](../research/coverage-relations.md#case-114) |
| `InformationRegister` | — | [П](../research/coverage-adoption.md#case-055) | — | — | — | [П](../research/coverage-adoption.md#case-054) | [П](../research/coverage-adoption.md#case-059) |
| `AccumulationRegister` | — | [П](../research/coverage-adoption.md#case-055) | — | — | — | [П](../research/coverage-adoption.md#case-054) | [П](../research/coverage-adoption.md#case-059) |
| `ChartOfCharacteristicTypes` | — | [П](../research/coverage-adoption.md#case-065) [О](../research/coverage-adoption.md#case-065) | [П](../research/coverage-relations.md#case-119) | — | — | [П](../research/coverage-adoption.md#case-065) | — |
| `ChartOfAccounts` | — | — | — | — | — | — | — |
| `AccountingRegister` | — | [П](../research/coverage-adoption.md#case-055) | — | — | — | [П](../research/coverage-adoption.md#case-054) | [П](../research/coverage-adoption.md#case-059) |
| `ChartOfCalculationTypes` | — | — | — | — | — | — | — |
| `CalculationRegister` | — | [П](../research/coverage-adoption.md#case-055) | — | — | — | [П](../research/coverage-adoption.md#case-054) | [П](../research/coverage-adoption.md#case-059) [О](../research/coverage-relations.md#case-110) |
| `BusinessProcess` | [от 8.3.25](../research/coverage-classes.md#возможности-платформы-для-cfe) | [П](../research/coverage-adoption.md#case-050) | [П](../research/coverage-adoption.md#case-043) | — | — | [П](../research/coverage-adoption.md#case-046) | [П](../research/coverage-adoption.md#case-049) |
| `Task` | [от 8.3.25](../research/coverage-classes.md#возможности-платформы-для-cfe) | [П](../research/coverage-adoption.md#case-050) | [П](../research/coverage-adoption.md#case-045) | — | — | [П](../research/coverage-adoption.md#case-046) | [П](../research/coverage-adoption.md#case-049) |
| `ExternalDataSource` | [от 8.3.24](../research/coverage-classes.md#возможности-платформы-для-cfe) | [П](../research/coverage-adoption.md#case-060) | — | — | [П](../research/coverage-adoption.md#case-060) | — | — |
| `IntegrationService` | [от 8.3.20](../research/coverage-classes.md#возможности-платформы-для-cfe) | [П](../research/coverage-adoption.md#case-040) | — | — | [П](../research/coverage-adoption.md#case-040) | [П](../research/coverage-adoption.md#case-066) | [П](../research/coverage-adoption.md#case-039) |
| `Bot` | — | — | — | — | — | — | — |
| `WebSocketClient` | — | — | — | — | — | — | — |
| `PaletteColor` | — | — | — | — | — | — | — |

### Дочерние и внешние классы

| Класс | Платформа | Заимствование | Правка | Имя | Снятие | Ресурс | Свои дети |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `AccountingFlag` | — | — | — | — | — | — | — |
| `AddressingAttribute` | — | — | [П](../research/coverage-adoption.md#case-047) | — | — | — | — |
| `Attribute` | — | [П](../research/coverage-relations.md#case-103) | [П](../research/coverage-relations.md#case-115) | — | — | — | — |
| `Column` | — | — | — | — | — | — | — |
| `Command` | — | — | — | — | — | — | — |
| `Cube` | — | — | — | — | — | — | — |
| `Dimension` | — | [П](../research/coverage-adoption.md#case-056) | — | — | [П](../research/coverage-adoption.md#case-056) | — | — |
| `DimensionTable` | — | — | — | — | — | — | — |
| `EnumValue` | — | — | — | — | — | — | — |
| `ExtDimensionAccountingFlag` | — | — | — | — | — | — | — |
| `ExternalDataProcessor` | — | [н/п](../research/coverage-classes.md#externaldataprocessor) | [н/п](../research/coverage-classes.md#externaldataprocessor) | [н/п](../research/coverage-classes.md#externaldataprocessor) | [н/п](../research/coverage-classes.md#externaldataprocessor) | [н/п](../research/coverage-classes.md#externaldataprocessor) | [н/п](../research/coverage-classes.md#externaldataprocessor) |
| `ExternalReport` | — | [н/п](../research/coverage-classes.md#externalreport) | [н/п](../research/coverage-classes.md#externalreport) | [н/п](../research/coverage-classes.md#externalreport) | [н/п](../research/coverage-classes.md#externalreport) | [н/п](../research/coverage-classes.md#externalreport) | [н/п](../research/coverage-classes.md#externalreport) |
| `Field` | — | — | [П](../research/coverage-adoption.md#case-061) | — | — | — | — |
| `Form` | — | [П](../research/coverage-forms.md#case-200) | — | — | [П](../research/coverage-forms.md#case-200) | — | [П](../research/coverage-forms.md#case-200) |
| `Function` | — | — | — | — | — | — | — |
| `IntegrationServiceChannel` | — | — | — | — | — | — | — |
| `Method` | — | — | — | — | — | — | — |
| `Operation` | — | — | — | — | — | — | — |
| `Parameter` | — | — | — | — | — | — | — |
| `Recalculation` | — | — | — | — | — | — | — |
| `Resource` | — | [П](../research/coverage-adoption.md#case-056) | — | — | [П](../research/coverage-adoption.md#case-056) | — | — |
| `Table` | — | — | [П](../research/coverage-adoption.md#case-061) | — | — | — | [П](../research/coverage-adoption.md#case-062) |
| `TabularSection` | — | [П](../research/coverage-relations.md#case-103) | — | — | — | — | [П](../research/coverage-relations.md#case-111) |
| `Template` | — | [П](../research/coverage-relations.md#case-100) | [П](../research/coverage-relations.md#case-095) | — | — | [П](../research/coverage-relations.md#case-091) | — |
| `URLTemplate` | — | — | — | — | — | — | — |

### Условия отдельных проверок

- [`CalculationRegister` · Свои дети · О](../research/coverage-relations.md#case-110) — Добавление собственного пересчёта к заимствованному регистру отклонено. Локальная форма проверена отдельно.
- [`ChartOfCharacteristicTypes` · Заимствование · П](../research/coverage-adoption.md#case-065) — Первое заимствование проверено с resource_cf. При прежней проверке компилятор отклонил прямую сборку ПВХ.
- [`ChartOfCharacteristicTypes` · Заимствование · О](../research/coverage-adoption.md#case-065) — При прежней проверке компилятор отклонил прямую сборку XML. С нативным образцом пакет проверен.
- [`Constant` · Заимствование · О](../research/coverage-adoption.md#case-066) — При прежней проверке обратная сверка при первом заимствовании из XML завершилась ошибкой.
- [`DocumentJournal` · Заимствование · П](../research/coverage-adoption.md#case-065) — Первое заимствование проверено с resource_cf. При прежней проверке компилятор отклонил прямую сборку ПВХ.
- [`Enum` · Заимствование · П](../research/coverage-adoption.md#case-065) — Первое заимствование проверено с resource_cf. При прежней проверке компилятор отклонил прямую сборку ПВХ.
- [`FilterCriterion` · Заимствование · П](../research/coverage-adoption.md#case-065) — Первое заимствование проверено с resource_cf. При прежней проверке компилятор отклонил прямую сборку ПВХ.
- [`Report` · Имя · О](../research/coverage-relations.md#case-109) — При прежнем имени в основной конфигурации обновление расширения отклонено.
- [`SettingsStorage` · Заимствование · П](../research/coverage-adoption.md#case-065) — Первое заимствование проверено с resource_cf. При прежней проверке компилятор отклонил прямую сборку ПВХ.
