## Why

Подключение CLI и MCP уже работает на Python. Поиск, получение описаний и
нативное чтение всё ещё запускают OneScript для формирования RPC и разбора
части ответов. Перенос этих операций даёт рабочий набор чтения без OneScript.

## What Changes

- Перенести `objects.search`, внутреннюю проверку `objects.check` и
  `objects.read` с `format="native"` на Python.
- Открыть получение описания по UUID без чтения тела как `objects.describe`
  в CLI и `crs_objects_describe` в MCP.
- Проверять версии и полноту снимков существующими Python-читателями.

## Capabilities

### New Capabilities

- `python-repository-object-reads`: поиск, описания и нативные снимки по HTTP(S)/TCP.

### Modified Capabilities

## Impact

- Python-клиент, CLI, MCP, мост OneScript и документация.
- XML/BSL-представление, компиляция и операции записи остаются отдельными этапами.
