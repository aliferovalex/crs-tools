# python-repository-xml-reads Specification

## Purpose

Выдавать XML и BSL выбранного объекта хранилища 1С через Python и ibcmd-rs,
с общей проверкой нативных снимков для CLI, MCP и адресной подготовки.

## Requirements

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

### Requirement: Общий источник читаемых снимков

Внутренняя операция `objects.sources` SHALL получать проверенные снимки через
тот же Python-читатель и сохранять формат входа для адресной подготовки.

#### Scenario: Источники подготовки

- **WHEN** подготовка запрашивает снимки и имена контекста
- **THEN** ответ содержит идентификатор хранилища, UUID версии, снимки и описания
- **AND** получение этих данных не запускает OneScript

### Requirement: Коллекция пересчётов регистра расчёта

CRS SHALL распознавать хранимый дочерний пересчёт в нативном теле регистра расчёта по UUID класса и SHALL сверять имена из текущих дескрипторов.

#### Scenario: Адресная выгрузка регистра расчёта

- **WHEN** нативный регистр содержит отдельно хранимые пересчёты
- **THEN** XML регистра включает имена пересчётов в дочерней коллекции
- **AND** прочтение имён не требует тел этих пересчётов

### Requirement: Читаемый модуль, пропущенный при экспорте

CRS SHALL восстанавливать BSL из исходного CF, если ibcmd-rs оставил односоставный поток непрозрачным и CRS подтвердил прямого владельца, версию, маршрут Module и читаемое содержимое.

#### Scenario: Модуль набора записей пересчёта

- **WHEN** ibcmd-rs выдаёт декларацию пересчёта и пропускает его читаемый поток модуля
- **THEN** результат экспорта включает BSL по пути владельца и указывает исходный ключ потока

#### Scenario: Неподтверждённое представление

- **WHEN** прямая принадлежность, версия или читаемость потока не подтверждается
- **THEN** CRS сохраняет исходную классификацию потока

### Requirement: Целый Rights.xml из адресных снимков роли

Публичное XML-чтение роли SHALL использовать адресный экспорт выбранного потока прав с подтверждёнными телами целей. CRS SHALL разрешать поля по владельцам в графе версии. Тела зависимостей SHALL запрашиваться по необходимости. Лимит read_context_bodies SHALL учитывать все полученные тела.

#### Scenario: Право на поле регистра расчёта

- **WHEN** CLI или MCP читает роль с правом на поле регистра расчёта
- **THEN** ответ содержит декларацию и целый Rights.xml роли
- **AND** контекст получает тела регистра, плана и корня из согласованной версии
- **AND** внешний поток целевого объекта не загружается для определения его имени

#### Scenario: Недоступный XML или смена версии

- **WHEN** экспорт прав не подтверждается в пределах бюджета и текущей версии
- **THEN** ответ содержит нативную роль и статус XML недоступен
- **AND** при смене версии весь результат отклоняется

### Requirement: Адресный XML владельца хранимых форм и макетов

При адресном чтении владельца хранимых форм или макетов CRS SHALL получать нативные тела нужных дочерних объектов по графу текущей версии. CRS SHALL учитывать эти тела в бюджете чтения. Адресный XML-результат SHALL содержать только декларацию и целые ресурсы выбранного владельца.

#### Scenario: Справочник с хранимой формой

- **WHEN** пользователь читает XML справочника с хранимой формой через `scoped`
- **THEN** декларация сохраняет имя формы, а в результат входят только файлы справочника
- **AND** нативный поток формы не запрашивается

#### Scenario: Только декларация владельца формы или макета

- **WHEN** пользователь читает тот же объект через `declaration_only`
- **THEN** возвращается только декларация с именами дочерних объектов
- **AND** внешние потоки не запрашиваются

### Requirement: Адресное чтение мест хранения и состава функциональной опции

CRS SHALL получать декларацию функциональной опции и её параметра из проверенного адресного CF-фрагмента. Владельца встроенного поля CRS SHALL определять по подтверждённому графу версии и зарегистрированному UUID.

#### Scenario: Место хранения опции в реквизите справочника

- **WHEN** опция ссылается на встроенный реквизит
- **THEN** адресный XML возвращает полное имя реквизита и состав опции
- **AND** для определения имени CRS получает тело владельца в пределах бюджета чтения

#### Scenario: Использование параметра в измерении регистра

- **WHEN** параметр ссылается на встроенное измерение регистра сведений
- **THEN** XML содержит полное имя измерения и возвращает только декларацию параметра

### Requirement: Контекст именованных типов из нативного шаблона

При наличии именованного TypeId в шаблоне типа CRS SHALL получать тела неявных зависимостей текущей записи и сохранять общий бюджет чтения.

#### Scenario: Чтение справочника с определяемым типом

- **WHEN** тело реквизита использует TypeId определяемого типа
- **THEN** адресный экспорт получает тело связанного типа без его внешних потоков и сохраняет имя типа в декларации реквизита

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

### Requirement: Read the platform configuration name prefix in XML

CRS SHALL preserve a verified native Configuration NamePrefix in the XML declaration delivered to the caller. A temporary compiler representation SHALL remain separate from the authenticated native CF and its public digests.

#### Scenario: Export a configuration with a populated prefix

- **WHEN** a caller exports Configuration XML for a supported native layout and the root has a nonempty prefix
- **THEN** the exported declaration has the same root UUID and prefix as the native root
- **AND** the original CF and its record versions remain unchanged

### Requirement: Recover chart declarations containing typed accounting flags

For verified ChartOfAccounts layouts where the compiler omits the declaration solely because of the recognized accounting flag representation, CRS SHALL recover the original whole declaration with each flag's UUID, scope, name, order and type. Temporary projections SHALL remain separate from the original CF and exported resources.

#### Scenario: Export flags whose names match across scopes

- **WHEN** a chart has flags of supported native types and names repeated across AccountingFlag and ExtDimensionAccountingFlag
- **THEN** the exported declaration retains both flags under their original distinct UUIDs and scopes
- **AND** the original CF and neighboring exported files are unchanged

### Requirement: Read nonempty predefined accounts without subkonto

CRS SHALL recover the whole Predefined.xml for a verified chart with a zero subkonto limit. Any temporary characteristic types owner and empty table SHALL remain inside the compiler input. The public resource SHALL retain the expected original owner, account UUIDs and hierarchy.

#### Scenario: Read a chart with no named subkonto owner

- **WHEN** a caller reads a chart with a zero subkonto limit and existing predefined accounts
- **THEN** the complete file is available with the same account UUIDs, properties and nested items as the platform XML
- **AND** source CF bytes and other exported files are preserved

### Requirement: Read predefined calculation types with native two-column links

CRS SHALL recover a whole predefined calculation resource with verified native Base or Leading links when the linked plans and their values can be resolved in the same source. The recovered file SHALL retain the UUID, name, application fields and link sequence of each item. Source and other exported records SHALL remain unchanged.

#### Scenario: Read a cross-plan leading link by its native identity

- **WHEN** a caller reads a calculation plan with an existing leading link to a predefined type in another plan
- **THEN** the resource names the verified plan and the correct predefined value from the pinned source
- **AND** the temporary projection does not become part of the output CF or published XML

#### Scenario: A linked native plan is unavailable

- **WHEN** the linked owner or predefined value cannot be verified
- **THEN** CRS reports the omitted resource without substituting a name

### Requirement: Expose verified canonical calculation table column paths

Addressed XML reading of a managed calculation form SHALL normalize a substituted standard table column path using the same native binding verification as complete export when the owner and form layout are available.

#### Scenario: The form is exported independently

- **WHEN** the selected layout and its owner are available from the same snapshot
- **AND** an exported standard column uses the name of the table control as a path segment
- **THEN** the response uses the canonical path only after it has verified the native binding

### Requirement: Read native information register additional indexes

Configuration and addressed XML export SHALL recover the AdditionalIndexes.xml resource
from the platform-confirmed InformationRegister .3 record when the native
resource, owner, and field selectors can be established. It SHALL preserve
the order of indexes and ordered fields and bind the recovered file to its
original native version. Unknown native layouts SHALL remain opaque.

#### Scenario: Recover a whole additional index resource

- **WHEN** ibcmd-rs leaves the verified information register stream opaque and its selectors are known
- **THEN** the complete file appears in the export and coverage records the original stream owner

### Requirement: Read standard information register index fields

Where the native information register index contains supported standard field
selectors, CRS SHALL recover Period, Recorder, LineNumber, and Active in
their original positions. It SHALL preserve an unknown selector as an
unsupported resource.

#### Scenario: A recorder-subordinate register has an index on a standard field

- **WHEN** a recognized standard selector is present in the index
- **THEN** the exported AdditionalIndexes.xml contains its platform field name at the corresponding position

### Requirement: Read verified legacy managed form control layouts

When a native managed form uses the measured revision 55 layout with a counted sequence of supported legacy fields, CRS SHALL recover missing layout data through a temporary stock compiler projection. Recovery SHALL preserve the original CF and BSL and SHALL verify the ordered native field IDs and names before publishing the XML.

#### Scenario: Recover a whole form from a native source

- **WHEN** ibcmd-rs exports a legacy managed form without its native root controls
- **THEN** the recovered XML matches the source form's native control identities and retains the original form version
- **AND** an export index remains bound to the original CF

#### Scenario: Unproven projected output

- **WHEN** the projection changes control identities or leaves a picture UUID without a qualified reference
- **THEN** the projection SHALL NOT be published as a verified whole form

### Requirement: Managed form XML preserves verified standard picture references

CRS SHALL preserve Designer names for standard pictures with a verified native identity on managed forms and SHALL stage an equivalent compiler spelling when preparing managed form XML.

#### Scenario: Whole form has a standard picture that ibcmd-rs exports by UUID

- **WHEN** ibcmd-rs exports a numeric standard picture reference with a measured Designer name and the form stream contains that typed reference
- **THEN** the managed form XML contains the Designer name, and an indexed export binds the corrected XML to its original native record

#### Scenario: A form containing a measured picture is compiled

- **WHEN** a managed form XML file with a measured standard picture name is prepared for a repository package
- **THEN** CRS gives ibcmd-rs the equivalent numeric reference and verifies the resulting form using the original XML target

#### Scenario: A legacy form picture identity has no verified name

- **WHEN** a recovered legacy layout contains an unresolved picture reference
- **THEN** CRS keeps the existing rules for unavailable layouts and does not invent a Designer name

### Requirement: Read verified legacy layout tables and columns

CRS SHALL recover a whole managed form with a measured legacy native table layout while preserving the original native input and its bindings.

#### Scenario: An older Designer table is omitted by the stock exporter

- **WHEN** a managed form contains a supported older table and its complete nested layout can be verified
- **THEN** the whole Form.xml contains the table and its ordered column identities, and is suitable for whole-file change preparation

#### Scenario: A table contains a property or structure that cannot be verified

- **WHEN** the projection cannot verify the table layout or produces unresolved binding paths
- **THEN** CRS SHALL NOT claim that projection is a verified whole form

### Requirement: Read verified Designer revision 59 table forms

CRS SHALL recover verified managed forms using Designer layout 59 and table revision 73 without changing the source stream.

#### Scenario: A table contains implicit Designer decorations

- **WHEN** a managed form contains a supported table and the decoration profiles are verified
- **THEN** the complete Form.xml contains its table, ordered columns, named decorations, explicit settings and original data paths

#### Scenario: The matched source contains an unverified decoration

- **WHEN** a Designer table layout cannot be verified because an implicit record differs from its profile
- **THEN** CRS leaves the layout unavailable for editing and retains the native stream and any readable module

### Requirement: Read verified native managed form group trees

CRS SHALL preserve the group types and ordered child hierarchy of a verified native managed form through whole XML export.

#### Scenario: An older Designer form contains nested groups

- **WHEN** the native group envelope and its descendants match supported control profiles
- **THEN** the complete Form.xml contains the same group kind, child identities and hierarchy and can be used for whole-file package preparation

#### Scenario: A group has an unsupported descendant or an unverified layout

- **WHEN** the projection lacks proof of the complete group tree
- **THEN** CRS does not publish that layout as verified whole form XML and retains its native stream and readable BSL

### Requirement: Preserve measured visibility and search records in native tables

CRS SHALL preserve explicit visibility and verified search decorations when exporting a table from a supported native form.

#### Scenario: An older table has an explicit visibility record

- **WHEN** a revision 70 table has the measured visibility record
- **THEN** the complete Form.xml retains its columns, properties and bindings after stock export

#### Scenario: Search decorations already use revision 6

- **WHEN** a revision 73 table contains verified revision 6 search decorations
- **THEN** the exported form retains the visible search controls and their correct links

#### Scenario: A source property cannot be verified in XML

- **WHEN** the projection loses a verified native property
- **THEN** CRS does not publish the resulting XML as a complete form

### Requirement: Preserve measured native form layout properties through XML

CRS SHALL preserve ChildItemsTitleLocation and table MarkRequiredComplete on supported native layouts.

#### Scenario: Stock export omits a measured property

- **WHEN** the original native stream contains a measured form or table property and the exported form identity can be verified
- **THEN** the complete XML contains the Designer value and the original source index remains consistent with the corrected XML

#### Scenario: A form property is edited or reset to its default

- **WHEN** supported whole form XML changes or removes one of the measured properties
- **THEN** local package preparation preserves the requested value or native default and verifies the complete XML by reverse export

#### Scenario: An addressed form command interface uses common commands

- **WHEN** a managed form command bar or navigation panel names a common command in an Item Command element
- **THEN** the scoped compiler receives the referenced common command declaration from the verified context

### Requirement: Preserve conditional appearance and group properties of measured form layouts

CRS SHALL preserve conditional appearance and the measured group properties of whole managed forms.

#### Scenario: Conditional appearance accompanies form attribute declarations

- **WHEN** a projected form has attribute declarations and its original native tail carries conditional appearance
- **THEN** CRS verifies declaration identities separately and publishes the compiler-verified conditional appearance within the same XML

#### Scenario: A group layout property changes

- **WHEN** supported whole form XML changes or resets a measured group title placement or collapsed representation
- **THEN** the compiled form preserves the requested value and the whole XML is verified

#### Scenario: A collapsed representation names an ambiguous or missing control

- **WHEN** a collapsed representation cannot be matched to an exact control in the same form
- **THEN** CRS rejects the local preparation

#### Scenario: An addressed form uses a stored or standard metadata command

- **WHEN** a managed form button or form command interface item names a command on a metadata object
- **THEN** scoped compilation includes the referenced owner's declaration and its stored command when applicable

### Requirement: Read witnessed unary Filled conditional appearance from the original form

CRS SHALL preserve a witnessed unary Filled rule in the whole managed form XML.

#### Scenario: The stock exporter rejects the Filled rule

- **WHEN** a managed form contains a native conditional appearance stream with verified unary Filled rules and bindings
- **THEN** CRS exports the whole verified form including the original rules and binds it to the original native stream version

#### Scenario: An addressed XML edit uses existing native bindings

- **WHEN** the edit removes a witnessed rule or selects an existing form control with retained predicate, appearance parameters and verified native field bindings
- **THEN** CRS prepares the updated native settings and verifies the entire target Form.xml before packing the change

#### Scenario: An independently compiled form changes a Filled rule

- **WHEN** the supplied native form stream has the verified owner identity and its recovered complete XML matches the requested whole XML
- **THEN** package preparation may use that stream through the existing verified form_cf path

#### Scenario: A rule or its bindings cannot be verified

- **WHEN** the native settings, the bindings, the XML ownership or the remaining layout fail verification
- **THEN** CRS does not publish that form as complete XML

### Requirement: Read witnessed revision 4 column groups

CRS SHALL preserve a witnessed revision 4 column group when exporting a whole managed form.

#### Scenario: An older column group requires a default in the temporary form

- **WHEN** the original managed form has the witnessed property record and group identity
- **THEN** the complete and addressed exports include the verified group and its child controls, tied to the original native stream version

#### Scenario: The form includes a supported Filled rule

- **WHEN** the temporary projection also removes a verified conditional appearance section for stock export
- **THEN** the recovered XML includes both the group and the original conditional appearance

#### Scenario: Preparation receives a recovered form

- **WHEN** CRS prepares a change from a verified recovered form and supported compilation or a verified form_cf supplies the native output
- **THEN** complete target XML is verified against the package stream before the package is published

#### Scenario: The Designer regenerates unchanged native bindings in a title-only edit

- **WHEN** complete XML changes only titles of witnessed column groups and the supplied CF also regenerates the attributes table
- **THEN** CRS takes the verified compiled titles, retains the original attributes and bindings, assigns a new stream stamp and verifies the whole requested XML

### Requirement: Read witnessed native form decorations

CRS SHALL preserve verified label and picture decorations in a whole managed form.

#### Scenario: An older form contains a supported decoration

- **WHEN** a managed form contains a witnessed revision 12 label or picture decoration
- **THEN** the complete and addressed exports include the decoration, context menu and tooltip with their verified identity and link the output to the original form stream

#### Scenario: The form includes an unverified decoration

- **WHEN** a native decoration or its exported controls fail the witnessed shape or identity checks
- **THEN** CRS does not publish the projected form as complete XML

#### Scenario: An older table excludes standard commands

- **WHEN** a managed form has a witnessed revision 70 table whose native exclusion IDs are known
- **THEN** the complete XML retains the corresponding excluded commands for that table

#### Scenario: CF compilation normalizes unrelated fields during a title-only edit

- **WHEN** a whole-form edit changes only verified plain label titles and a supplied CF fails the native verification due to unrelated normalization
- **THEN** CRS can retain the original form fields and transfer only the compiled native title records, subject to the normal native and whole XML verification

### Requirement: Read verified legacy input fields with native picture references

CRS SHALL preserve witnessed text input choices, autofill hints, time choices and native picture references in a whole managed form.

#### Scenario: An older form contains input settings omitted by the stock converter

- **WHEN** a whole-form projection proves the identity of an input field and one of its witnessed native input settings
- **THEN** CRS restores that value in the output and rejects a conflicting value or an unverified owner

#### Scenario: A platform picture has a verified numeric reference

- **WHEN** the numeric picture reference has a witnessed spelling and occurs as a typed reference in the original native form
- **THEN** CRS verifies and retains that exact XML reference

#### Scenario: A usual group orders two independent properties differently

- **WHEN** the verified adjacent ShowLeftMargin and Format properties occur in the two witnessed orders
- **THEN** the whole-form comparison accepts equivalent values in either order and detects changes to either property

### Requirement: Preserve witnessed group and field visibility properties

CRS SHALL preserve the native meaning of witnessed legacy group title and progress-bar visibility properties in whole managed-form XML.

#### Scenario: An older group is exported with a surplus title flag

- **WHEN** a witnessed revision 35 usual group would omit ShowTitle and the compiler emits a false property
- **THEN** CRS omits that property for the matching native group and retains other explicit title flags

#### Scenario: A legacy progress bar is hidden

- **WHEN** the matching native field has a witnessed false visibility flag and the compiler omits Visible
- **THEN** CRS includes Visible=false for that field and verifies the whole form using the original stream

### Requirement: Preserve witnessed legacy form properties, events and rules

CRS SHALL preserve verified legacy form card, palette, drag, scale, event and conditional appearance data in a whole form export.

#### Scenario: The compiler omits a witnessed native property

- **WHEN** the original stream proves a card-button property, picture drag property or form scale variant
- **THEN** CRS restores that exact value at the matching owner and preserves whole-form verification

#### Scenario: The compiler cannot emit the witnessed palette name directly

- **WHEN** the original button contains the verified Purple palette tuple and the compiler decodes its temporary substitute
- **THEN** CRS restores Purple at that same button and retains the original stream binding

#### Scenario: The compiler writes a known root event as its UUID

- **WHEN** the root event UUID and its handler match the verified native event table
- **THEN** CRS emits the Designer event name and retains that handler

#### Scenario: A form has a boolean equality rule

- **WHEN** the native conditional appearance has a verified Equal predicate with a typed boolean and proven field binding
- **THEN** CRS preserves the predicate, target selection and presentation values in the exported XML

### Requirement: Preserve witnessed legacy search and chart properties

CRS SHALL preserve verified search, hyperlink, table and chart data in whole forms.

#### Scenario: An older control has options omitted or rejected by the compiler

- **WHEN** a witnessed native control proves a hyperlink, search decoration, table property or excluded standard command
- **THEN** CRS restores that exact value at the matching control and retains the original stream binding

#### Scenario: A form contains a witnessed chart event or chart settings

- **WHEN** a matching native field proves a chart event and handler or a matching attribute proves a supported chart settings variant
- **THEN** CRS restores the event or settings in the whole exported form and verifies their original owner and value

### Requirement: Preserve witnessed account-type conditions in a managed form

CRS SHALL preserve conditional appearance with a verified AccountType value and original field binding.

#### Scenario: An account-type comparison has a verified binding

- **WHEN** a managed form contains a supported Equal predicate to an enterprise AccountType value
- **THEN** CRS preserves the original type, value and comparison in the whole-form XML

### Requirement: Preserve witnessed legacy planner data

CRS SHALL preserve verified settings, callbacks and user visibility in whole managed-form XML.

#### Scenario: An older form contains explicit per-role visibility

- **WHEN** the original stream proves common and role-specific visibility
- **THEN** CRS verifies each named XML role against its original UUID and retains all native flags

#### Scenario: The compiler omits witnessed planner data

- **WHEN** the original stream proves calendar style, planner properties, named callbacks or the supported planner behavior
- **THEN** CRS restores that exact data at the matching XML owner and binds the whole export to the original form stream

### Requirement: Preserve witnessed legacy graphical template properties

CRS SHALL preserve verified legacy decoration shapes and line groups in whole graphical template XML. CRS SHALL bind the template and its picture companions to the original native stream and version.

#### Scenario: The compiler rejects a graphical template with witnessed values

- **WHEN** a GraphicalSchema template has a witnessed decoration shape or a witnessed line group
- **THEN** CRS exports the template and its picture companions through ibcmd-rs and restores the original value at the matching XML item

#### Scenario: The exported asset differs from the native template identity

- **WHEN** the native declaration, projected item identity or property, or the companion path cannot be verified
- **THEN** CRS SHALL preserve the export failure for that asset

### Requirement: Read witnessed spreadsheets with an empty format table

CRS SHALL export the whole XML of a spreadsheet template with the witnessed empty MOXCEL format table. CRS SHALL remove the temporary format only when no emitted field refers to it and bind the result to the original stream and version.

#### Scenario: An empty format table is rejected by the stock writer

- **WHEN** a bound spreadsheet stream has the witnessed empty layout and the stock compiler reports an incomplete format plan
- **THEN** CRS exports the whole asset via a verified temporary format entry
- **AND** the published template XML has an empty format table

#### Scenario: The temporary format could affect the document

- **WHEN** the emitted XML refers to the temporary format or the native slot is unverified
- **THEN** CRS leaves the export failure unresolved

### Requirement: Read witnessed legacy constant declarations

CRS SHALL recover the complete XML of a verified legacy constant whose generated ValueKey IDs are implicit, using the original object UUID and retaining the original native version binding.

#### Scenario: The compiler omits a witnessed legacy constant

- **WHEN** ibcmd-rs reports an opaque constant and its native layout matches the verified legacy shape
- **THEN** CRS exports the declaration with the original properties and value type, stored Manager and ValueManager IDs, and Designer-compatible ValueKey IDs.

#### Scenario: The legacy declaration has an unrecognized structure

- **WHEN** a constant does not match the verified layout
- **THEN** CRS retains the original export diagnostic without creating a declaration.

### Requirement: Read repeated languages in verified owner presentations

CRS SHALL recover a whole Document or Catalog declaration when an otherwise exportable presentation with repeated language entries is omitted by the compiler's native reader.

#### Scenario: An owner presentation has two entries for the same language

- **WHEN** the native declaration matches a verified layout and the compiler exports its temporary projection
- **THEN** CRS returns the whole XML with every title and description entry in storage order, preserving the original native version binding.

### Requirement: Read repeated languages in verified inline metadata

CRS SHALL preserve repeated languages in the owner synonym and the supported localized fields of Catalog and Document inline attributes and tabular sections.

#### Scenario: An inline attribute or section has repeated localized entries

- **WHEN** ibcmd-rs omits a declaration and a temporary projection of its verified localized lists can be exported
- **THEN** CRS verifies the owner and child identities and restores the original ordered entries to their corresponding XML fields while retaining the original native version binding.

### Requirement: Read verified extended type links on Catalog and Document attributes

CRS SHALL preserve `LinkItem=4` of verified Catalog and Document direct or tabular attributes in full XML.

#### Scenario: An attribute has a type link with item four

- **WHEN** ibcmd-rs omits the declaration and accepts a temporary projection of its type link item
- **THEN** CRS verifies the owner and attribute identities and the projected link, preserves its data path and restores the original value and native version binding.

### Requirement: Preserve verified extended unsigned LinkItem values

CRS SHALL recover verified extended unsigned `LinkItem` values in local Catalog and Document declaration export when ibcmd-rs accepts the existing type link after temporarily projecting only that value.

#### Scenario: An ibcmd-rs release omits an attribute with an extended LinkItem

- **WHEN** the owner, inline UUIDs and projected link in the exported XML agree with the source
- **THEN** CRS restores the original external representation of the value and retains the original native version binding.

### Requirement: Read verified defined types in filter criteria

CRS SHALL preserve defined type sets in FilterCriterion XML when a verified registered DefinedType binds their native TypeId and the exporter supports the remaining declaration.

#### Scenario: An exporter rejects a resolved defined type

- **WHEN** a scoped or indexed export omits the criterion because of its type pattern
- **THEN** CRS verifies the rest of the declaration through the compiler and restores the defined type sets using their original TypeIds.
- **AND** CRS retains the original native version bindings.

### Requirement: Read verified legacy exchange plan declarations

CRS SHALL preserve revision-33 exchange plan declarations and verified revision-1 direct attributes when ibcmd-rs can export their complete projected declaration.

#### Scenario: An exchange plan uses the witnessed old record layouts

- **WHEN** ibcmd-rs omits the original declaration and accepts its temporary projection
- **THEN** CRS returns the whole XML after verifying the original identities and implicit defaults and retains the original native version bindings.

### Requirement: Read DataProcessor tabular fields with empty design-time references

When the stock exporter skips a DataProcessor declaration with a recognized tabular attribute layout and an all-zero DesignTimeRef, CRS SHALL recover the original XML semantics using temporary compiler input and verified owner, section and attribute identities.

#### Scenario: An empty design-time reference is stored on a string column

- **WHEN** ibcmd-rs omits a DataProcessor containing a string column with a zero owner and zero value DesignTimeRef
- **THEN** CRS returns the verified XML declaration with the empty typed value and the original source version
- **AND** referenced enumeration values and other properties are preserved

#### Scenario: An opaque declaration has no verified matching value

- **WHEN** the affected native slots or corresponding XML properties cannot be verified
- **THEN** CRS reports the declaration unavailable

### Requirement: Read Task declarations with stored templates

When ibcmd-rs cannot read a Task because its verified stored Template collection is nonempty, CRS SHALL recover the Task XML with the registered template names in native order. CRS SHALL bind those names to native child UUIDs and preserve all original source versions.

#### Scenario: An indexed configuration contains a Task with templates

- **WHEN** the template UUIDs have verified child declarations at their native owner's canonical paths
- **THEN** the Task XML contains those names in collection order
- **AND** the original template files and native version bindings are preserved

#### Scenario: An addressed Task declaration is requested

- **WHEN** verified repository descriptions identify the registered template children
- **THEN** CRS returns the whole Task declaration with the registered template names
- **AND** the declaration does not require the contents of the template streams

#### Scenario: A template binding cannot be verified

- **WHEN** the child's UUID, class, owner or canonical path does not match the evidence
- **THEN** CRS SHALL report the complete declaration as unavailable

### Requirement: Read nonempty ValueType fills in characteristic-type charts

CRS SHALL recover a verified nonempty TypeDescription in the ValueType standard attribute of a chart of characteristic types when stock export refuses the declaration. Recovery SHALL render the native pattern in the same versioned compiler context, preserve the chart's actual type and preserve the original source versions.

#### Scenario: The ValueType fill has its own type pattern

- **WHEN** a recognized nonempty ValueType fill differs from the chart's own type pattern
- **THEN** the complete XML contains both type descriptions in their original positions
- **AND** their references resolve in the verified compiler context

### Requirement: XML readback recovers native dynamic list settings storage

XML readback SHALL preserve the native DynamicListsUserSettingsStorage assignment in the whole verified Configuration.xml when the root layout, registered storage UUID and native target name are proven. An indexed export SHALL continue to identify the original CF and root version.

#### Scenario: An existing Configuration uses a settings storage for dynamic lists

- **WHEN** the checked native assignment names a registered SettingsStorage and blocks the stock root export
- **THEN** CRS exports the whole Configuration.xml containing the qualified storage name, preserving the original native root

### Requirement: Read addressed extension XML from revision 6 snapshots

Python SHALL accept the complete revision 6 version tokens when preparing a temporary compiler image for addressed XML and BSL reads. Any derived UUIDs SHALL remain confined to temporary compiler service records. Repository versions and native output SHALL retain all twenty bytes.

#### Scenario: An extension object can be represented by the compiler

- **WHEN** a selected object and its required context carry revision 6 metadata
- **THEN** the temporary compiler representation accepts the exact native stream inventory
- **AND** the response returns XML and BSL after the existing compiler coverage checks succeed

#### Scenario: A compiler cannot represent a requested asset

- **WHEN** the inventory or compiler output fails verification
- **THEN** the read reports the XML representation as unavailable and retains the native result when requested

### Requirement: Read revision 59 forms with measured empty implicit command panels

CRS SHALL recover form XML when the compiler rejects a revision 59 trailer with measured empty implicit command panels. CRS SHALL restrict the projection to the matching panel records and verify the resulting form against the native source.

#### Scenario: An empty standard panel changes the root trailer length

- **WHEN** a CF or CFE form has a verified empty implicit panel in a measured slot
- **THEN** CRS exports the complete form using the temporary projection and restores measured native form properties in its XML
- **AND** a custom or unverified panel does not qualify for the projection

### Requirement: Read witnessed composite constant types

CRS SHALL recover the complete XML of a verified constant that contains multiple distinct supported primitives, or combines supported primitives with registered defined types or verified direct references of registered root owners when the compiler refuses to read the native body. The source body and version binding SHALL stay intact.

#### Scenario: An opaque constant contains a supported primitive and defined types

- **WHEN** the native constant has a verified declaration layout and each generated type resolves to a uniquely registered DefinedType in the same CF
- **THEN** CRS exports the complete declaration through a temporary projection and restores the verified TypeSet alternatives
- **AND** it preserves the primitive qualifiers, metadata identities and original native version binding

#### Scenario: A strict CFE export omits the same native constant layout

- **WHEN** the constant and its defined types are registered in the same CFE and the temporary projection exports all records
- **THEN** CRS restores the complete declaration in the compiler's native CFE order while retaining the original archive and other exported files

#### Scenario: A constant has several primitive alternatives

- **WHEN** a verified constant in CF or CFE contains multiple distinct supported primitives with or without verified defined types
- **THEN** CRS SHALL use the stock type reader in a temporary context to recover the full native pattern in the order of the target XML format
- **AND** the declaration SHALL retain all supported primitive qualifiers and the source archive identity

#### Scenario: A constant contains an unverified type

- **WHEN** the constant layout or type ownership cannot be proven from the native CF or CFE
- **THEN** CRS retains the original diagnostic without publishing a partial declaration

#### Scenario: A constant contains a direct catalog reference

- **WHEN** a verified composite constant has a direct reference whose generated TypeId belongs to a uniquely registered catalog
- **THEN** CRS SHALL recover the complete native type using the catalog's verified TypeId in the compiler context
- **AND** the recovered XML SHALL preserve the direct Type element and the other alternatives

#### Scenario: A constant contains verified direct references

- **WHEN** a verified composite constant has direct references whose generated TypeIds belong to uniquely registered root owners with verified reference profiles
- **THEN** CRS SHALL recover the complete native type using temporary declarations with the verified TypeIds in the compiler context
- **AND** the recovered XML SHALL use the verified owner class and name in each direct Type element and preserve the other alternatives

### Requirement: Verify native help pages across the compiler export envelope

CRS SHALL verify the complete Help inventory and compare HTML pages using
the existing normalization for the UTF-8 BOM, fixed Designer DOCTYPE and
line endings. The same comparison SHALL apply to verified page slots of
rebuilt native Help. Attachments SHALL remain byte-for-byte identical and
the rebuilt native structure and other values SHALL match the source.

#### Scenario: The compiler adds the known HTML export prefix

- **WHEN** a whole exported help page differs from the native page only by the recognized export prefix or line endings
- **THEN** CRS recognizes the complete page as verified

#### Scenario: The compiler changes page content or an attachment

- **WHEN** content, an unsupported DOCTYPE, a required page, or any attachment differs from the native help stream
- **THEN** CRS rejects the exact proof for that resource

#### Scenario: Reloading the source Help adds a page BOM

- **WHEN** the compiled source Help differs from the native Help only by the recognized HTML envelope of a verified page
- **THEN** CRS accepts the source proof
- **AND** CRS rejects a change to an attachment payload, a page slot, or another native field

### Requirement: Recover additional index export by the verified native table

CRS SHALL preserve the native version and ownership of a recovered index
resource. It SHALL accept a known index export failure only after independently
verifying the whole native resource. If the stock export resolves a field
in the wrong table scope, CRS SHALL use the native field names and refresh
the corresponding export index.

#### Scenario: The stock exporter cannot resolve a standard field

- **WHEN** the stock report cannot export a proven index stream
- **THEN** CRS recovers its XML from the verified owner and native selectors
- **AND** unrelated export failures remain visible

### Requirement: Read a retained adopted template from addressed snapshots

CRS SHALL export the whole XML declaration and any selected resource of a retained adopted extension template from verified repository snapshots, including known companion files. CRS SHALL verify the template's native parent registration and use the extension compatibility and resolved declaration context from the same repository version.

#### Scenario: An adopted template has a local override

- **WHEN** addressed snapshots provide the selected template, its registered owners and required declaration context
- **THEN** the complete XML declaration and resource SHALL be exported with ownership matching the selected UUID

#### Scenario: An adopted template inherits its resource

- **WHEN** the verified native template has an inherited resource state and no local stream
- **THEN** the addressed export SHALL contain the declaration without inventing a local resource

### Requirement: Read an adopted XDTO over addressed extension snapshots

CRS SHALL export the declaration and any selected local schema of a verified
adopted XDTO from a scoped extension image. It SHALL verify native membership
and schema presence and preserve the complete selected stream.

#### Scenario: The caller requests declaration only

- **WHEN** an adopted package is read with declaration-only scope
- **THEN** CRS returns the verified declaration without downloading schema content

### Requirement: Именованные значения выбранного ресурса

CRS SHALL при чтении выбранного потока управляемой формы учитывать подтверждённые нативные зависимости предопределённых значений на той же версии.

#### Scenario: Подтверждённое значение
- **WHEN** тип и значение согласованы с объявлением и нативным потоком связанного объекта
- **THEN** адресное и полное чтение предоставляют XML с именованной ссылкой
- **AND** вспомогательный поток поставщика не попадает в состав файлов формы

#### Scenario: Значение отсутствует
- **WHEN** ссылка формы указывает на отсутствующее предопределённое значение
- **THEN** клиент сохраняет нативный ответ и не выдаёт неподтверждённое имя в XML

### Requirement: Чтение сохранённого корня основной конфигурации с маркером 67

CRS SHALL распознавать при структурном чтении основной конфигурации блок из 60 полей с маркером 67 и девятью общими полями после проверки принадлежности к корню.

#### Scenario: Правильная идентичность
- **WHEN** UUID, обёртка и общий блок корректны
- **THEN** доступны коллекции и строка версии без разрешения произвольной записи свойств

#### Scenario: Несовпадение или регистрация расширения
- **WHEN** UUID неверен или при чтении только основной конфигурации найден блок регистрации расширения
- **THEN** структурное чтение отклоняется

### Requirement: Чтение старых зарегистрированных корней расширений

CRS SHALL распознавать у зарегистрированных расширений маркер 62 с 55 полями и маркер 63 с 56 полями при корректных идентичности и регистрациях.

#### Scenario: Раздельные режимы совместимости
- **WHEN** значения режима отличаются
- **THEN** временная выгрузка в Конфигураторе требует независимой сверки режима расширения с XML и проверки нативных записей, а обычная адресная сборка отклоняется

#### Scenario: Ошибка регистрации
- **WHEN** количество регистраций не соответствует полям или не совпадает UUID корня
- **THEN** CRS отклоняет корень до выгрузки

### Requirement: Адаптивный контекст XML-чтения

CRS SHALL применять общий бюджет ресурсов к адресному чтению и проверенному чтению зависимостей. При отсутствии явно заданного предела стандартная порция получения тел не ограничивает их общее количество при достаточных ресурсах.

#### Scenario: Большая выборка небольших записей

- **WHEN** полное чтение одного объекта требует нескольких порций
- **THEN** CRS сохраняет привязку к версии, проверяет объём и не отклоняет результат только из-за суммарного числа тел

#### Scenario: Задан жёсткий предел

- **WHEN** для полного контекста нужно больше тел или байтов, чем разрешено явными настройками
- **THEN** CRS не выдаёт неполное представление как подтверждённое

### Requirement: Раздельная проверка макета и предопределённых данных
CRS SHALL отделять проверку подчинённого макета от проверки ресурсов его владельца при адресном чтении.

#### Scenario: Справочник с макетом и предопределёнными элементами
- **WHEN** для проверки ресурсов справочника требуется декларация подчинённого макета
- **THEN** CRS проверяет регистрацию макета и запрошенные ресурсы владельца раздельно, сохраняя отказ при неизвестной диагностике выбранного объекта
