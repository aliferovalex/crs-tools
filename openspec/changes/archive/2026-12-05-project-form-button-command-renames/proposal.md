## Why

Старые `Button/CommandName` мешают подготовке целого Form.xml после переименования внешней команды или владельца стандартного действия.

## What Changes

Подтверждать старую привязку по исходному нативному полю конкретной кнопки. Обновлять имя при сохранении UUID и кода действия. Проверять целый Form.xml с ibcmd-rs.

## Capabilities

### Modified Capabilities

- `complete-xml-change-planning`
- `partial-xml-change-planning`
- `python-local-preparation`
