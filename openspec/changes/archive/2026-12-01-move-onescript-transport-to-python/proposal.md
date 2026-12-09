## Why

Прямой пакет OneScript сохраняет второй транспорт HTTP и TCP.
Общий транспорт Python уже обслуживает CLI, MCP и файловые вызовы пакета.

## What Changes

- Направить прямые запросы пакета OneScript в общий транспорт Python.
- Использовать общую проверку TCP-адреса и заголовка.
- Сохранить публичные сигнатуры и возвращаемые структуры транспорта.

## Capabilities

### Modified Capabilities

- `onescript-crs-tools-package`

## Impact

Прямому пакету нужен Python. Путь задаётся через CRS_IO_PYTHON
или берётся из PATH.
