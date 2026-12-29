# Покрытие CF

<!-- Генератор: python tools/build_commit_coverage.py. Источник: docs/coverage/evidence.json -->

[Обзор и обозначения](../commit-coverage.md) · [CF](configuration.md) · [CFE](extensions.md) · [Механизмы](mechanisms.md) · [Реестр](evidence.json)

Правка относится к телу объекта. Имя означает переименование с прежним UUID. Ресурс — внешний поток, включая BSL. Порядок проверяется при неизменном составе. Отметка относится только к примеру по ссылке.

## Основная конфигурация

### Корень и верхний уровень

| Класс | Создание | Правка | Имя | Удаление | Ресурс | Замена UUID | Порядок |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `Configuration` | [н/п](../research/coverage-classes.md#configuration) | [С](../research/coverage-classes.md#configuration) | [П](../research/coverage-classes.md#configuration) | [н/п](../research/coverage-classes.md#configuration) | [С](../research/coverage-classes.md#configuration) | — | — |
| `Language` | [П](../research/coverage-classes.md#language) | [П](../research/coverage-classes.md#language) | — | [П](../research/coverage-classes.md#language) | — | — | — |
| `Subsystem` | [С](../research/coverage-classes.md#subsystem) | [С](../research/coverage-classes.md#subsystem) | [П](../research/coverage-classes.md#subsystem) | [С](../research/coverage-classes.md#subsystem) | [П](../research/coverage-classes.md#subsystem) | — | — |
| `StyleItem` | [П](../research/coverage-classes.md#styleitem) | — | — | — | — | — | — |
| `Style` | [П](../research/coverage-classes.md#style) | — | — | — | [П](../research/coverage-classes.md#style) | — | — |
| `CommonPicture` | [П](../research/coverage-classes.md#commonpicture) | — | [П](../research/coverage-relations.md#case-086) | — | [П](../research/coverage-classes.md#commonpicture) | [П](../research/coverage-relations.md#case-085) | — |
| `Interface` | [П](../research/coverage-classes.md#interface) | [П](../research/coverage-classes.md#interface) | — | [П](../research/coverage-classes.md#interface) | — | — | — |
| `SessionParameter` | [С](../research/coverage-classes.md#sessionparameter) | — | — | [С](../research/coverage-classes.md#sessionparameter) | — | — | — |
| `Role` | [С](../research/coverage-classes.md#role) | — | [П](../research/coverage-dependencies.md#case-150) | [П](../research/coverage-classes.md#role) | [С](../research/coverage-classes.md#role) [П](../research/coverage-dependencies.md#case-138) [Н](../research/workspace-storage.md#владельцы-справочников-в-адресной-выборке-cf) | [П](../research/coverage-classes.md#role) | — |
| `CommonTemplate` | [П](../research/coverage-classes.md#commontemplate) | [П](../research/coverage-classes.md#commontemplate) | — | — | [П](../research/coverage-classes.md#commontemplate) | — | — |
| `FilterCriterion` | [П](../research/coverage-classes.md#filtercriterion) | [П](../research/coverage-classes.md#filtercriterion) | — | [П](../research/coverage-classes.md#filtercriterion) | — | — | — |
| `CommonModule` | [С](../research/coverage-classes.md#commonmodule) | [П](../research/workspace-storage.md#перенос-свойств-деклараций-и-управляемой-формы) | [П](../research/coverage-classes.md#commonmodule) | [С](../research/coverage-classes.md#commonmodule) | [С](../research/coverage-classes.md#commonmodule) | [П](../research/coverage-classes.md#eventsubscription) | — |
| `CommonAttribute` | [П](../research/coverage-classes.md#commonattribute) | [П](../research/coverage-classes.md#commonattribute) | — | — | — | — | — |
| `ExchangePlan` | [С](../research/coverage-classes.md#exchangeplan) | [С](../research/coverage-classes.md#exchangeplan) | — | [С](../research/coverage-classes.md#exchangeplan) | [С](../research/coverage-classes.md#exchangeplan) | — | — |
| `XDTOPackage` | [П](../research/coverage-classes.md#xdtopackage) | — | [П](../research/coverage-classes.md#xdtopackage) | [П](../research/coverage-classes.md#xdtopackage) | [П](../research/coverage-classes.md#xdtopackage) | — | — |
| `WebService` | [П](../research/coverage-classes.md#webservice) | [П](../research/coverage-classes.md#webservice) | — | [П](../research/coverage-classes.md#webservice) | [П](../research/coverage-classes.md#webservice) | — | — |
| `HTTPService` | [С](../research/coverage-classes.md#httpservice) | [С](../research/coverage-classes.md#httpservice) | — | [С](../research/coverage-classes.md#httpservice) | [С](../research/coverage-classes.md#httpservice) | — | — |
| `WSReference` | [П](../research/coverage-classes.md#wsreference) | [П](../research/coverage-classes.md#wsreference) | [П](../research/coverage-classes.md#wsreference) | [П](../research/coverage-classes.md#wsreference) | [П](../research/coverage-classes.md#wsreference) | — | — |
| `EventSubscription` | [П](../research/coverage-classes.md#eventsubscription) | [П](../research/coverage-classes.md#eventsubscription) | — | [П](../research/coverage-classes.md#eventsubscription) | — | — | — |
| `ScheduledJob` | [П](../research/coverage-classes.md#scheduledjob) | [П](../research/coverage-classes.md#scheduledjob) | — | [П](../research/coverage-classes.md#scheduledjob) | [П](../research/coverage-classes.md#scheduledjob) | — | — |
| `SettingsStorage` | [П](../research/coverage-classes.md#settingsstorage) | [П](../research/coverage-classes.md#settingsstorage) | — | [П](../research/coverage-classes.md#settingsstorage) | — | — | — |
| `FunctionalOption` | [П](../research/coverage-classes.md#functionaloption) | [П](../research/coverage-classes.md#functionaloption) | — | [П](../research/coverage-classes.md#functionaloption) | — | — | — |
| `FunctionalOptionsParameter` | [П](../research/coverage-classes.md#functionaloptionsparameter) | [П](../research/coverage-classes.md#functionaloptionsparameter) | — | [П](../research/coverage-classes.md#functionaloptionsparameter) | — | — | — |
| `DefinedType` | [П](../research/coverage-classes.md#definedtype) | [П](../research/coverage-classes.md#definedtype) | — | [П](../research/coverage-classes.md#definedtype) | — | — | — |
| `CommonCommand` | [П](../research/coverage-classes.md#commoncommand) | [П](../research/coverage-classes.md#commoncommand) | [П](../research/coverage-dependencies.md#case-150) | [П](../research/coverage-classes.md#commoncommand) | [П](../research/coverage-classes.md#commoncommand) | — | — |
| `CommandGroup` | [П](../research/coverage-classes.md#commandgroup) | [П](../research/coverage-classes.md#commandgroup) | [П](../research/coverage-dependencies.md#case-150) | [П](../research/coverage-classes.md#commandgroup) | — | — | — |
| `Constant` | [С](../research/coverage-classes.md#constant) | [С](../research/coverage-classes.md#constant) [П](../research/workspace-storage.md#прямая-компиляция-xml-в-записи-config) [Н](../research/workspace-storage.md#независимая-сверка-нативных-свойств-с-конфигуратором) | — | [С](../research/coverage-classes.md#constant) | — | — | — |
| `CommonForm` | [С](../research/coverage-classes.md#commonform) | [П](../research/workspace-storage.md#перенос-свойств-деклараций-и-управляемой-формы) [Н](../research/workspace-storage.md#независимая-сверка-нативных-свойств-с-конфигуратором) | [П](../research/coverage-classes.md#commonform) | [С](../research/coverage-classes.md#commonform) | [С](../research/coverage-classes.md#commonform) [П](../research/workspace-storage.md#перенос-свойств-деклараций-и-управляемой-формы) [Н](../research/workspace-storage.md#независимая-сверка-нативных-свойств-с-конфигуратором) [О](../research/workspace-storage.md#прямая-компиляция-xml-в-записи-config) | — | — |
| `Catalog` | [С](../research/coverage-classes.md#catalog) | [С](../research/coverage-classes.md#catalog) | [П](../research/coverage-classes.md#catalog) [К](../research/coverage-classes.md#catalog) | [С](../research/coverage-classes.md#catalog) | [С](../research/coverage-classes.md#catalog) | [П](../research/coverage-rules.md#автоматические-и-явные-изменения) | [П](../research/coverage-rules.md#общая-сборка-и-регистрация) |
| `Document` | [С](../research/coverage-classes.md#document) | [С](../research/coverage-classes.md#document) | [С](../research/coverage-classes.md#document) [К](../research/rename.md#нативный-запрос-при-переименовании-документа-с-формой) | [С](../research/coverage-classes.md#document) | [Н](../research/coverage-classes.md#document) | — | — |
| `DocumentNumerator` | [П](../research/coverage-classes.md#documentnumerator) | [П](../research/coverage-classes.md#documentnumerator) | [П](../research/coverage-dependencies.md#case-146) | [П](../research/coverage-classes.md#documentnumerator) | — | — | — |
| `Sequence` | [П](../research/coverage-classes.md#sequence) | [П](../research/coverage-classes.md#sequence) | — | [П](../research/coverage-classes.md#sequence) | [П](../research/coverage-classes.md#sequence) | — | — |
| `DocumentJournal` | [П](../research/coverage-classes.md#documentjournal) | [П](../research/coverage-classes.md#documentjournal) | — | [П](../research/coverage-classes.md#documentjournal) | — | — | — |
| `Enum` | [С](../research/coverage-classes.md#enum) | [С](../research/coverage-classes.md#enum) | — | [С](../research/coverage-classes.md#enum) | — | — | — |
| `Report` | [С](../research/coverage-classes.md#report) | [С](../research/coverage-classes.md#report) | — | — | [Н](../research/coverage-classes.md#report) | — | — |
| `DataProcessor` | [С](../research/coverage-classes.md#dataprocessor) | [С](../research/coverage-classes.md#dataprocessor) | — | — | [Н](../research/coverage-classes.md#dataprocessor) | — | — |
| `InformationRegister` | [П](../research/coverage-classes.md#informationregister) | [П](../research/coverage-classes.md#informationregister) | [П](../research/coverage-classes.md#informationregister) | [П](../research/coverage-classes.md#informationregister) | [П](../research/coverage-routes.md#ссылки-и-ресурсы) | — | — |
| `AccumulationRegister` | [П](../research/coverage-classes.md#accumulationregister) | [П](../research/coverage-classes.md#accumulationregister) | — | — | [П](../research/coverage-classes.md#accumulationregister) | — | — |
| `ChartOfCharacteristicTypes` | [С](../research/coverage-classes.md#chartofcharacteristictypes) | [С](../research/coverage-classes.md#chartofcharacteristictypes) | — | [С](../research/coverage-classes.md#chartofcharacteristictypes) | [Н](../research/coverage-classes.md#chartofcharacteristictypes) | — | — |
| `ChartOfAccounts` | [С](../research/coverage-classes.md#chartofaccounts) | [С](../research/coverage-classes.md#chartofaccounts) | — | [С](../research/coverage-classes.md#chartofaccounts) | [Н](../research/coverage-classes.md#chartofaccounts) | — | — |
| `AccountingRegister` | [П](../research/coverage-classes.md#accountingregister) | [П](../research/coverage-classes.md#accountingregister) | — | — | — | — | — |
| `ChartOfCalculationTypes` | [С](../research/coverage-classes.md#chartofcalculationtypes) | [С](../research/coverage-classes.md#chartofcalculationtypes) | — | [С](../research/coverage-classes.md#chartofcalculationtypes) | [П](../research/coverage-classes.md#chartofcalculationtypes) | — | — |
| `CalculationRegister` | [С](../research/coverage-classes.md#calculationregister) | [П](../research/coverage-classes.md#calculationregister) | [П](../research/coverage-classes.md#calculationregister) | [С](../research/coverage-classes.md#calculationregister) | — | — | — |
| `BusinessProcess` | [С](../research/coverage-classes.md#businessprocess) | [С](../research/coverage-classes.md#businessprocess) | — | [С](../research/coverage-classes.md#businessprocess) | [П](../research/coverage-classes.md#businessprocess) | — | — |
| `Task` | [С](../research/coverage-classes.md#task) | [С](../research/coverage-classes.md#task) | — | [С](../research/coverage-classes.md#task) | — | [П](../research/coverage-dependencies.md#case-135) | — |
| `ExternalDataSource` | [П](../research/coverage-classes.md#externaldatasource) | [П](../research/coverage-classes.md#externaldatasource) | — | [П](../research/coverage-classes.md#externaldatasource) | — | — | — |
| `IntegrationService` | [П](../research/coverage-classes.md#integrationservice) | [П](../research/coverage-classes.md#integrationservice) | — | [П](../research/coverage-classes.md#integrationservice) | [П](../research/coverage-classes.md#integrationservice) | — | — |
| `Bot` | [П](../research/coverage-classes.md#bot) | [П](../research/coverage-classes.md#bot) | — | [П](../research/coverage-classes.md#bot) | [П](../research/coverage-classes.md#bot) | — | — |
| `WebSocketClient` | [П](../research/coverage-classes.md#websocketclient) | [П](../research/coverage-classes.md#websocketclient) | — | [П](../research/coverage-classes.md#websocketclient) | [П](../research/coverage-classes.md#websocketclient) | — | — |
| `PaletteColor` | [С](../research/coverage-classes.md#palettecolor) | [П](../research/coverage-classes.md#palettecolor) | [П](../research/coverage-classes.md#palettecolor) | [С](../research/coverage-classes.md#palettecolor) | — | — | — |

### Дочерние и внешние классы

| Класс | Создание | Правка | Имя | Удаление | Ресурс | Замена UUID | Порядок |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `AccountingFlag` | [П](../research/coverage-classes.md#accountingflag) | — | — | — | — | [П](../research/coverage-classes.md#accountingflag) | — |
| `AddressingAttribute` | — | [П](../research/coverage-classes.md#addressingattribute) | — | — | — | — | — |
| `Attribute` | [С](../research/coverage-classes.md#attribute) | [С](../research/coverage-classes.md#attribute) | [С](../research/coverage-classes.md#attribute) [П](../research/coverage-relations.md#case-084) | [С](../research/coverage-classes.md#attribute) | — | — | — |
| `Column` | [П](../research/coverage-classes.md#column) | [П](../research/coverage-classes.md#column) | — | — | — | — | — |
| `Command` | [П](../research/coverage-classes.md#command) | — | [П](../research/coverage-classes.md#command) | — | [П](../research/coverage-classes.md#command) | — | — |
| `Cube` | [П](../research/coverage-classes.md#cube) | [П](../research/coverage-classes.md#cube) | — | — | — | — | — |
| `Dimension` | [П](../research/coverage-classes.md#dimension) | [П](../research/coverage-classes.md#dimension) | — | [П](../research/coverage-classes.md#dimension) | — | — | — |
| `DimensionTable` | [П](../research/coverage-classes.md#dimensiontable) | [П](../research/coverage-classes.md#dimensiontable) | — | — | — | — | — |
| `EnumValue` | [С](../research/coverage-classes.md#enumvalue) | — | [П](../research/coverage-relations.md#case-078) | [С](../research/coverage-classes.md#enumvalue) | — | — | [Г](../research/coverage-rules.md#как-переносить-результаты-на-новые-сценарии) |
| `ExtDimensionAccountingFlag` | [П](../research/coverage-classes.md#extdimensionaccountingflag) | — | — | — | — | [П](../research/coverage-classes.md#extdimensionaccountingflag) | — |
| `ExternalDataProcessor` | [н/п](../research/coverage-classes.md#externaldataprocessor) | [н/п](../research/coverage-classes.md#externaldataprocessor) | [н/п](../research/coverage-classes.md#externaldataprocessor) | [н/п](../research/coverage-classes.md#externaldataprocessor) | [н/п](../research/coverage-classes.md#externaldataprocessor) | [н/п](../research/coverage-classes.md#externaldataprocessor) | [н/п](../research/coverage-classes.md#externaldataprocessor) |
| `ExternalReport` | [н/п](../research/coverage-classes.md#externalreport) | [н/п](../research/coverage-classes.md#externalreport) | [н/п](../research/coverage-classes.md#externalreport) | [н/п](../research/coverage-classes.md#externalreport) | [н/п](../research/coverage-classes.md#externalreport) | [н/п](../research/coverage-classes.md#externalreport) | [н/п](../research/coverage-classes.md#externalreport) |
| `Field` | — | [П](../research/coverage-classes.md#field) | [П](../research/coverage-classes.md#field) | — | — | — | — |
| `Form` | [С](../research/coverage-classes.md#form) | [П](../research/coverage-forms.md#case-168) | [П](../research/coverage-classes.md#form) | [С](../research/coverage-classes.md#form) | [С](../research/coverage-classes.md#form) | [П](../research/coverage-forms.md#case-217) | — |
| `Function` | [П](../research/coverage-classes.md#function) | [П](../research/coverage-classes.md#function) | — | [П](../research/coverage-classes.md#function) | — | — | — |
| `IntegrationServiceChannel` | [П](../research/coverage-classes.md#integrationservicechannel) | [П](../research/coverage-classes.md#integrationservicechannel) | — | [П](../research/coverage-classes.md#integrationservicechannel) | — | — | — |
| `Method` | [С](../research/coverage-classes.md#method) | — | — | [С](../research/coverage-classes.md#method) | — | — | — |
| `Operation` | [П](../research/coverage-classes.md#operation) | — | [П](../research/coverage-classes.md#operation) | — | — | — | — |
| `Parameter` | — | — | — | — | — | — | — |
| `Recalculation` | [С](../research/coverage-classes.md#recalculation) | [П](../research/coverage-classes.md#recalculation) | — | [С](../research/coverage-classes.md#recalculation) | [П](../research/coverage-classes.md#recalculation) | — | — |
| `Resource` | [П](../research/coverage-classes.md#resource) | [П](../research/coverage-classes.md#resource) | [П](../research/coverage-classes.md#resource) | [П](../research/coverage-classes.md#resource) | — | — | — |
| `Table` | [П](../research/coverage-classes.md#table) | [П](../research/coverage-classes.md#table) | — | — | — | — | — |
| `TabularSection` | [С](../research/coverage-classes.md#tabularsection) | — | [П](../research/coverage-relations.md#case-084) | — | — | — | — |
| `Template` | [П](../research/coverage-classes.md#template) | [П](../research/coverage-classes.md#template) | [П](../research/coverage-classes.md#template) | [П](../research/coverage-classes.md#template) | [П](../research/coverage-classes.md#template) | — | — |
| `URLTemplate` | [С](../research/coverage-classes.md#urltemplate) | — | — | — | — | — | — |

### Условия отдельных проверок

- [`Catalog` · Имя · К](../research/coverage-classes.md#catalog) — Запрос Конфигуратора принят сервером. Для пакета CRS подтверждена локальная проверка.
- [`CommonForm` · Ресурс · О](../research/workspace-storage.md#прямая-компиляция-xml-в-записи-config) — Только прямой вывод записей audit-empty-stage 0.0.13-alpha на 8.3.27.1936. При AutoTitle=false нативный поток отличается от overlay даже при одинаковом XML. Для этой формы проверена подготовка через CF на архивном выпуске.
- [`Document` · Имя · К](../research/rename.md#нативный-запрос-при-переименовании-документа-с-формой) — Отдельно изучен запрос Конфигуратора. Помещение пакетов CRS проверено в версиях 25 и 26.
- [`EnumValue` · Порядок · Г](../research/coverage-rules.md#как-переносить-результаты-на-новые-сценарии) — Гипотеза для сохранения состава. Сверить позиции и запрос на реальном перечислении до переноса правила языков.
- [`Form` · Замена UUID · П](../research/coverage-forms.md#case-217) — Перенос между справочниками с новым UUID.
- [`IntegrationService` · Создание · П](../research/coverage-classes.md#integrationservice) — Область подтверждают тесты CF, отдельно от проверок расширения.
- [`IntegrationService` · Удаление · П](../research/coverage-classes.md#integrationservice) — Область подтверждают тесты CF, отдельно от проверок расширения.
- [`IntegrationService` · Ресурс · П](../research/coverage-classes.md#integrationservice) — Область подтверждают тесты CF, отдельно от проверок расширения.
