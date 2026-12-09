## Why

MCP запускает Python CLI, который для сетевых операций запускает OneScript.
OneScript в свою очередь возвращается в Python для файлового обмена. Начинаем
убирать этот круг с подключения к хранилищу и чтения идентификатора его версии.

## What Changes

- Перенести `connect` и `crs_connect` на общий Python-клиент протокола CRS.
- Использовать существующий Python-транспорт для HTTP(S) и TCP.
- Сохранить схему профилей, JSON-ответов и имена операций MCP.
- Зафиксировать порядок следующих этапов переноса до тонкой оболочки OneScript.

## Capabilities

### New Capabilities

- `python-repository-connection`: подключение к хранилищу из JSON CLI и MCP без OneScript.

### Modified Capabilities

## Impact

- Python CLI, транспорт CRS, MCP и документация установки.
- Установленный пакет OneScript и операции, ещё использующие мост, сохраняют свои интерфейсы.
