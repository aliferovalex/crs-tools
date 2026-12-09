## Why

CLI и MCP читают нативные снимки на Python, а для чтения XML и BSL всё
ещё запускают OneScript для выбора тел и контекста. Перенос этого чтения
позволяет получить исходники через MCP с Python и ibcmd-rs.

## What Changes

- Перенести обычное, адресное чтение и режим одной XML-декларации на Python.
- Использовать существующие построители контекста и экспорт ibcmd-rs.
- Перевести внутренний адресный источник `objects.sources` на общий читатель.

## Capabilities

### New Capabilities

- `python-repository-xml-reads`: чтение XML и BSL объектов из CLI и MCP без OneScript.

### Modified Capabilities

## Impact

- Python-клиент, экспорт ibcmd-rs, мост OneScript и документация.
- Схема параметров, нативный результат и режимы представления сохраняются.
