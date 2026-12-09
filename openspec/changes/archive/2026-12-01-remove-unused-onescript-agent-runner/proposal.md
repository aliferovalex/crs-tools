## Why

После переноса агентского помещения на Python прежний внутренний
исполнитель OneScript остался в пакете без вызывающего кода.

## What Changes

- Удалить старый исполнитель и его регистрацию в пакете.
- Убрать старый путь из карты модулей.

## Capabilities

### Modified Capabilities

- `python-commit-execution`

## Impact

CLI и MCP продолжают использовать текущий Python API. Публичный клиент
пакета OneScript `CRSToolsКлиентХранилища` сохраняется.
