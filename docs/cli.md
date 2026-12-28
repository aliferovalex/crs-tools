# Справочник JSON CLI и MCP

<!-- Автоматическая сборка. Из корня проекта выполните python tools/build_cli_reference.py -->

[Сценарии](workflows.md) · [Установка](../INSTALL.md) · [Настройка MCP](mcp-install.md) · [Формат ответа и коды завершения](interfaces.md#json-cli)

Для разового вызова сохраните пример в UTF-8 как `request.json` и выполните
`python tools/crs.py --config crs.config.json --request request.json`.
В MCP выберите инструмент из таблицы и передайте `profile` и поля `params` на одном уровне.
Ответ CLI содержит `ok` и `result` либо `error`. В MCP читайте эти поля в `structuredContent`.
Примеры [вызова через MCP](workflows.md#как-передать-запрос) и [ответа CLI](interfaces.md#json-cli).
Замените тестовые UUID, версии, пути и нулевые хеши значениями своей задачи.
Относительные пути MCP отсчитываются от рабочего каталога сервера.

В примерах `test` — среда Git, `main-test` — профиль её основной конфигурации.
Для `workspace.init` нужен профиль со связью `sync_environment`.
Для `workspace.refresh` и разовых действий выбирайте профиль конкретного хранилища.
Локальные команды установки, диагностики компьютера и запуска сеанса описаны в [INSTALL](../INSTALL.md).

**Доступ.** «Чтение» соответствует подсказке MCP `readOnlyHint`.
«Локально» допускает изменение файлов, кэшей и рабочих копий. Оба режима могут обращаться к 1С.
Для записи в 1С в таблице указан флаг запуска MCP. Разрешение инструмента не заменяет
подтверждение конкретного плана. Примеры исполняемых запросов записи намеренно опущены.

В таблицах параметров `profile` всегда обязателен. Условные требования зависят
от выбранного действия. Точные схемы MCP, включая ограничения и вложенные поля,
доступны под примерами.

## Указатель

| JSON CLI | MCP | Доступ |
| --- | --- | --- |
| [`auth.set_password`](#authset_password) | `crs_auth_set_password` | Локально |
| [`changes.cleanup`](#changescleanup) | `crs_changes_cleanup` | `--allow-configuration-writes` |
| [`changes.commit`](#changescommit) | `crs_changes_commit` | `--allow-configuration-writes` |
| [`changes.plan`](#changesplan) | `crs_changes_plan` | Локально |
| [`changes.prepare`](#changesprepare) | `crs_changes_prepare` | Локально |
| [`changes.status`](#changesstatus) | `crs_changes_status` | Чтение |
| [`connect`](#connect) | `crs_connect` | Чтение |
| [`history.compare`](#historycompare) | `crs_history_compare` | Чтение |
| [`history.compare_object`](#historycompare_object) | `crs_history_compare_object` | Чтение |
| [`history.export_cf`](#historyexport_cf) | `crs_history_export_cf` | Локально |
| [`history.label.apply`](#historylabelapply) | `crs_history_label_apply` | `--allow-configuration-writes` |
| [`history.label.plan`](#historylabelplan) | `crs_history_label_plan` | Чтение |
| [`history.labels`](#historylabels) | `crs_history_labels` | Чтение |
| [`history.maintenance_preview`](#historymaintenance_preview) | `crs_history_maintenance_preview` | Чтение |
| [`history.object`](#historyobject) | `crs_history_object` | Чтение |
| [`history.recreate_objects`](#historyrecreate_objects) | `crs_history_recreate_objects` | Локально |
| [`history.restore_module`](#historyrestore_module) | `crs_history_restore_module` | Локально |
| [`history.restore_object`](#historyrestore_object) | `crs_history_restore_object` | Локально |
| [`history.restore_objects`](#historyrestore_objects) | `crs_history_restore_objects` | Локально |
| [`history.versions`](#historyversions) | `crs_history_versions` | Чтение |
| [`locks.list`](#lockslist) | `crs_locks_list` | Чтение |
| [`locks.release_preview`](#locksrelease_preview) | `crs_locks_release_preview` | Чтение |
| [`modules.prepare`](#modulesprepare) | `crs_modules_prepare` | Локально |
| [`modules.read`](#modulesread) | `crs_modules_read` | Локально |
| [`objects.describe`](#objectsdescribe) | `crs_objects_describe` | Чтение |
| [`objects.read`](#objectsread) | `crs_objects_read` | Чтение |
| [`objects.root_collections`](#objectsroot_collections) | `crs_objects_root_collections` | Чтение |
| [`objects.search`](#objectssearch) | `crs_objects_search` | Чтение |
| [`sessions.list`](#sessionslist) | `crs_sessions_list` | Чтение |
| [`users.apply`](#usersapply) | `crs_users_apply` | `--allow-user-writes` |
| [`users.copy.apply`](#userscopyapply) | `crs_users_copy_apply` | `--allow-user-writes` |
| [`users.copy.plan`](#userscopyplan) | `crs_users_copy_plan` | Чтение |
| [`users.list`](#userslist) | `crs_users_list` | Чтение |
| [`users.plan`](#usersplan) | `crs_users_plan` | Чтение |
| [`workspace.cleanup`](#workspacecleanup) | `crs_workspace_cleanup` | Локально |
| [`workspace.close`](#workspaceclose) | `crs_workspace_close` | Локально |
| [`workspace.compact`](#workspacecompact) | `crs_workspace_compact` | Локально |
| [`workspace.create`](#workspacecreate) | `crs_workspace_create` | Локально |
| [`workspace.diagnostics`](#workspacediagnostics) | `crs_workspace_diagnostics` | Локально |
| [`workspace.diff`](#workspacediff) | `crs_workspace_diff` | Чтение |
| [`workspace.edit`](#workspaceedit) | `crs_workspace_edit` | Локально |
| [`workspace.export_cf`](#workspaceexport_cf) | `crs_workspace_export_cf` | Локально |
| [`workspace.init`](#workspaceinit) | `crs_workspace_init` | Локально |
| [`workspace.instructions`](#workspaceinstructions) | `crs_workspace_instructions` | Чтение |
| [`workspace.prepare`](#workspaceprepare) | `crs_workspace_prepare` | Локально |
| [`workspace.refresh`](#workspacerefresh) | `crs_workspace_refresh` | Локально |
| [`workspace.status`](#workspacestatus) | `crs_workspace_status` | Чтение |
| [`workspace.storage`](#workspacestorage) | `crs_workspace_storage` | Чтение |
| [`workspace.sync`](#workspacesync) | `crs_workspace_sync` | Локально |
| [`workspace.transfer`](#workspacetransfer) | `crs_workspace_transfer` | Локально |
| [`workspace.update`](#workspaceupdate) | `crs_workspace_update` | Локально |

## auth.set_password

Открывает локальное окно сохранения пароля подключения для профиля Windows. Запись требует отдельного подтверждения в окне.

MCP `crs_auth_set_password` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `execute` | `true` | да | — |

```json
{"schema": 1, "action": "auth.set_password", "profile": "main-test", "params": {"execute": true}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "execute": {
      "type": "boolean",
      "const": true
    }
  },
  "required": [
    "profile",
    "execute"
  ],
  "additionalProperties": false
}
```

</details>

## changes.cleanup

Завершает подтверждённую операцию по журналу. Может снять захваты операции и установить согласованную метку.

MCP `crs_changes_cleanup` · `--allow-configuration-writes` · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `plan_file` | string | да | — |
| `approved_plan_sha256` | string | да | — |
| `execute` | `true` | да | — |

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "plan_file": {
      "type": "string",
      "minLength": 1
    },
    "approved_plan_sha256": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{64}$"
    },
    "execute": {
      "type": "boolean",
      "const": true
    }
  },
  "required": [
    "profile",
    "plan_file",
    "approved_plan_sha256",
    "execute"
  ],
  "additionalProperties": false
}
```

</details>

## changes.commit

Выполняет одну подтверждённую попытку помещения с проверкой результата.

MCP `crs_changes_commit` · `--allow-configuration-writes` · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `plan_file` | string | да | — |
| `approved_plan_sha256` | string | да | — |
| `execute` | `true` | да | — |

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "plan_file": {
      "type": "string",
      "minLength": 1
    },
    "approved_plan_sha256": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{64}$"
    },
    "execute": {
      "type": "boolean",
      "const": true
    }
  },
  "required": [
    "profile",
    "plan_file",
    "approved_plan_sha256",
    "execute"
  ],
  "additionalProperties": false
}
```

</details>

## changes.plan

Проверяет пакет, версии и захваты. Возвращает plan_file и plan_sha256 для подтверждения.

MCP `crs_changes_plan` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `prepared_directory` | string | да | — |
| `comment` | string | да | — |
| `label` | string | нет | — |

```json
{"schema": 1, "action": "changes.plan", "profile": "main-test", "params": {"prepared_directory": "packet", "comment": "Обновление обмена"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "prepared_directory": {
      "type": "string",
      "minLength": 1
    },
    "comment": {
      "type": "string",
      "minLength": 1
    },
    "label": {
      "type": "string",
      "minLength": 1
    }
  },
  "required": [
    "profile",
    "prepared_directory",
    "comment"
  ],
  "additionalProperties": false
}
```

</details>

## changes.prepare

Готовит пакет из правок XML. Для полной основы нужен baseline_directory, для адресной правки — object_id и expected_version, для расширения — base_cfe.

MCP `crs_changes_prepare` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `directory` | string | да | — |
| `baseline_directory` | string | нет | — |
| `output_directory` | string | да | — |
| `object_id` | uuid | нет | — |
| `expected_version` | integer | нет | — |
| `form_cf` | string | нет | — |
| `resource_cf` | string | нет | — |
| `base_cfe` | string | нет | — |
| `main_cf` | string | нет | — |

```json
{"schema": 1, "action": "changes.prepare", "profile": "main-test", "params": {"directory": "edited", "output_directory": "packet", "object_id": "00000000-0000-4000-8000-000000000001", "expected_version": 10}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "directory": {
      "type": "string",
      "minLength": 1
    },
    "baseline_directory": {
      "type": "string",
      "minLength": 1
    },
    "output_directory": {
      "type": "string",
      "minLength": 1
    },
    "object_id": {
      "type": "string",
      "minLength": 1,
      "format": "uuid"
    },
    "expected_version": {
      "type": "integer",
      "minimum": 1
    },
    "form_cf": {
      "type": "string",
      "minLength": 1
    },
    "resource_cf": {
      "type": "string",
      "minLength": 1
    },
    "base_cfe": {
      "type": "string",
      "minLength": 1
    },
    "main_cf": {
      "type": "string",
      "minLength": 1
    }
  },
  "required": [
    "profile",
    "directory",
    "output_directory"
  ],
  "additionalProperties": false
}
```

</details>

## changes.status

Читает журнал и состояние операции без повторной отправки пакета.

MCP `crs_changes_status` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `plan_file` | string | да | — |
| `plan_sha256` | string | да | — |

```json
{"schema": 1, "action": "changes.status", "profile": "main-test", "params": {"plan_file": "plan.json", "plan_sha256": "0000000000000000000000000000000000000000000000000000000000000000"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "plan_file": {
      "type": "string",
      "minLength": 1
    },
    "plan_sha256": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{64}$"
    }
  },
  "required": [
    "profile",
    "plan_file",
    "plan_sha256"
  ],
  "additionalProperties": false
}
```

</details>

## connect

Проверяет вход и возвращает текущую версию хранилища.

MCP `crs_connect` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |

```json
{"schema": 1, "action": "connect", "profile": "main-test", "params": {}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    }
  },
  "required": [
    "profile"
  ],
  "additionalProperties": false
}
```

</details>

## history.compare

Сравнивает версии постранично. Для сравнения модулей без выгрузки XML укажите content=native.

MCP `crs_history_compare` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `offset` | integer | нет | — |
| `limit` | integer | нет | — |
| `before_version` | integer | да | — |
| `after_version` | integer | да | — |
| `content` | `xml`, `native` | нет | — |

```json
{"schema": 1, "action": "history.compare", "profile": "main-test", "params": {"before_version": 10, "after_version": 11}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "offset": {
      "type": "integer",
      "minimum": 0,
      "maximum": 10000000
    },
    "limit": {
      "type": "integer",
      "minimum": 1,
      "maximum": 1000
    },
    "before_version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    },
    "after_version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    },
    "content": {
      "type": "string",
      "enum": [
        "xml",
        "native"
      ]
    }
  },
  "required": [
    "profile",
    "before_version",
    "after_version"
  ],
  "additionalProperties": false
}
```

</details>

## history.compare_object

Сравнивает один объект в двух версиях. Для BSL укажите format=native и проверьте streams[].bsl.

MCP `crs_history_compare_object` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `object_id` | uuid | да | — |
| `before_version` | integer | да | — |
| `after_version` | integer | да | — |
| `format` | `xml`, `native` | нет | `"xml"` |

```json
{"schema": 1, "action": "history.compare_object", "profile": "main-test", "params": {"object_id": "00000000-0000-4000-8000-000000000001", "before_version": 10, "after_version": 11}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "object_id": {
      "type": "string",
      "minLength": 1,
      "format": "uuid"
    },
    "before_version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    },
    "after_version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    },
    "format": {
      "type": "string",
      "enum": [
        "xml",
        "native"
      ],
      "default": "xml"
    }
  },
  "required": [
    "profile",
    "object_id",
    "before_version",
    "after_version"
  ],
  "additionalProperties": false
}
```

</details>

## history.export_cf

Сохраняет полный исторический CF в новый файл и возвращает SHA-256.

MCP `crs_history_export_cf` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `version` | integer | да | — |
| `output_file` | string | да | — |
| `expected_version_id` | uuid | нет | — |

```json
{"schema": 1, "action": "history.export_cf", "profile": "main-test", "params": {"version": 10, "output_file": "review.cf"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    },
    "output_file": {
      "type": "string",
      "minLength": 1
    },
    "expected_version_id": {
      "type": "string",
      "minLength": 1,
      "format": "uuid"
    }
  },
  "required": [
    "profile",
    "version",
    "output_file"
  ],
  "additionalProperties": false
}
```

</details>

## history.label.apply

Применяет подтверждённое изменение метки и перечитывает результат.

MCP `crs_history_label_apply` · `--allow-configuration-writes` · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `version` | integer | да | — |
| `name` | string | да | — |
| `comment` | string | нет | — |
| `operation` | `create`, `replace`, `delete` | нет | `"create"` |
| `approved_plan_sha256` | string | да | — |
| `execute` | `true` | да | — |

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    },
    "name": {
      "type": "string",
      "minLength": 1,
      "maxLength": 256
    },
    "comment": {
      "type": "string",
      "maxLength": 65536
    },
    "operation": {
      "type": "string",
      "enum": [
        "create",
        "replace",
        "delete"
      ],
      "default": "create"
    },
    "approved_plan_sha256": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{64}$"
    },
    "execute": {
      "type": "boolean",
      "const": true
    }
  },
  "required": [
    "profile",
    "version",
    "name",
    "approved_plan_sha256",
    "execute"
  ],
  "additionalProperties": false
}
```

</details>

## history.label.plan

Показывает состояние метки до и после изменения и отпечаток плана.

MCP `crs_history_label_plan` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `version` | integer | да | — |
| `name` | string | да | — |
| `comment` | string | нет | — |
| `operation` | `create`, `replace`, `delete` | нет | `"create"` |

```json
{"schema": 1, "action": "history.label.plan", "profile": "main-test", "params": {"version": 10, "name": "Review", "operation": "create"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    },
    "name": {
      "type": "string",
      "minLength": 1,
      "maxLength": 256
    },
    "comment": {
      "type": "string",
      "maxLength": 65536
    },
    "operation": {
      "type": "string",
      "enum": [
        "create",
        "replace",
        "delete"
      ],
      "default": "create"
    }
  },
  "required": [
    "profile",
    "version",
    "name"
  ],
  "additionalProperties": false
}
```

</details>

## history.labels

Возвращает страницу меток хранилища.

MCP `crs_history_labels` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `offset` | integer | нет | — |
| `limit` | integer | нет | — |
| `version` | integer | нет | — |
| `label` | string | нет | — |

```json
{"schema": 1, "action": "history.labels", "profile": "main-test", "params": {}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "offset": {
      "type": "integer",
      "minimum": 0,
      "maximum": 10000000
    },
    "limit": {
      "type": "integer",
      "minimum": 1,
      "maximum": 1000
    },
    "version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    },
    "label": {
      "type": "string",
      "minLength": 1
    }
  },
  "required": [
    "profile"
  ],
  "additionalProperties": false
}
```

</details>

## history.maintenance_preview

Оценивает затронутые версии для отката, сокращения или объединения истории. Только просмотр.

MCP `crs_history_maintenance_preview` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `offset` | integer | нет | — |
| `limit` | integer | нет | — |
| `operation` | `rollback`, `truncate`, `merge` | да | — |
| `version` | integer | нет | — |
| `from_version` | integer | нет | — |
| `to_version` | integer | нет | — |

```json
{"schema": 1, "action": "history.maintenance_preview", "profile": "main-test", "params": {"operation": "rollback", "version": 10}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "offset": {
      "type": "integer",
      "minimum": 0,
      "maximum": 10000000
    },
    "limit": {
      "type": "integer",
      "minimum": 1,
      "maximum": 1000
    },
    "operation": {
      "type": "string",
      "enum": [
        "rollback",
        "truncate",
        "merge"
      ]
    },
    "version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    },
    "from_version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    },
    "to_version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    }
  },
  "required": [
    "profile",
    "operation"
  ],
  "additionalProperties": false
}
```

</details>

## history.object

Возвращает историю указанного UUID.

MCP `crs_history_object` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `offset` | integer | нет | — |
| `limit` | integer | нет | — |
| `object_id` | uuid | да | — |
| `from_version` | integer | нет | — |
| `to_version` | integer | нет | — |

```json
{"schema": 1, "action": "history.object", "profile": "main-test", "params": {"object_id": "00000000-0000-4000-8000-000000000001"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "offset": {
      "type": "integer",
      "minimum": 0,
      "maximum": 10000000
    },
    "limit": {
      "type": "integer",
      "minimum": 1,
      "maximum": 1000
    },
    "object_id": {
      "type": "string",
      "minLength": 1,
      "format": "uuid"
    },
    "from_version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    },
    "to_version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    }
  },
  "required": [
    "profile",
    "object_id"
  ],
  "additionalProperties": false
}
```

</details>

## history.recreate_objects

Готовит воссоздание удалённых объектов с прежними UUID у текущих владельцев.

MCP `crs_history_recreate_objects` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `version` | integer | да | — |
| `object_ids` | array | да | — |
| `output_directory` | string | да | — |

```json
{"schema": 1, "action": "history.recreate_objects", "profile": "main-test", "params": {"version": 10, "object_ids": ["00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000002"], "output_directory": "packet"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    },
    "object_ids": {
      "type": "array",
      "items": {
        "type": "string",
        "minLength": 1,
        "format": "uuid"
      },
      "minItems": 1,
      "uniqueItems": true
    },
    "output_directory": {
      "type": "string",
      "minLength": 1
    }
  },
  "required": [
    "profile",
    "version",
    "object_ids",
    "output_directory"
  ],
  "additionalProperties": false
}
```

</details>

## history.restore_module

Готовит diff и пакет восстановления текста модуля из выбранной версии.

MCP `crs_history_restore_module` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `version` | integer | да | — |
| `object_id` | uuid | да | — |
| `module_path` | string | да | — |
| `output_directory` | string | да | — |

```json
{"schema": 1, "action": "history.restore_module", "profile": "main-test", "params": {"version": 10, "object_id": "00000000-0000-4000-8000-000000000001", "module_path": "Ext/Module.bsl", "output_directory": "packet"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    },
    "object_id": {
      "type": "string",
      "minLength": 1,
      "format": "uuid"
    },
    "module_path": {
      "type": "string",
      "minLength": 1
    },
    "output_directory": {
      "type": "string",
      "minLength": 1
    }
  },
  "required": [
    "profile",
    "version",
    "object_id",
    "module_path",
    "output_directory"
  ],
  "additionalProperties": false
}
```

</details>

## history.restore_object

Готовит восстановление файлов существующего объекта из истории.

MCP `crs_history_restore_object` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `version` | integer | да | — |
| `object_id` | uuid | да | — |
| `output_directory` | string | да | — |
| `restore_names` | boolean | нет | `false` |
| `restore_children` | boolean | нет | `false` |

```json
{"schema": 1, "action": "history.restore_object", "profile": "main-test", "params": {"version": 10, "object_id": "00000000-0000-4000-8000-000000000001", "output_directory": "packet"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    },
    "object_id": {
      "type": "string",
      "minLength": 1,
      "format": "uuid"
    },
    "output_directory": {
      "type": "string",
      "minLength": 1
    },
    "restore_names": {
      "type": "boolean",
      "default": false
    },
    "restore_children": {
      "type": "boolean",
      "default": false
    }
  },
  "required": [
    "profile",
    "version",
    "object_id",
    "output_directory"
  ],
  "additionalProperties": false
}
```

</details>

## history.restore_objects

Готовит единый пакет восстановления существующих объектов. Нужны как минимум два разных UUID.

MCP `crs_history_restore_objects` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `version` | integer | да | — |
| `object_ids` | array | да | — |
| `output_directory` | string | да | — |
| `restore_names` | boolean | нет | `false` |
| `restore_children` | boolean | нет | `false` |

```json
{"schema": 1, "action": "history.restore_objects", "profile": "main-test", "params": {"version": 10, "object_ids": ["00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000002"], "output_directory": "packet"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    },
    "object_ids": {
      "type": "array",
      "items": {
        "type": "string",
        "minLength": 1,
        "format": "uuid"
      },
      "minItems": 2,
      "uniqueItems": true
    },
    "output_directory": {
      "type": "string",
      "minLength": 1
    },
    "restore_names": {
      "type": "boolean",
      "default": false
    },
    "restore_children": {
      "type": "boolean",
      "default": false
    }
  },
  "required": [
    "profile",
    "version",
    "object_ids",
    "output_directory"
  ],
  "additionalProperties": false
}
```

</details>

## history.versions

Отбирает версии по периоду, автору, метке или объекту.

MCP `crs_history_versions` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `offset` | integer | нет | — |
| `limit` | integer | нет | — |
| `user` | string | нет | — |
| `include_user_names` | boolean | нет | `false` |
| `date_from` | date | нет | — |
| `date_to` | date | нет | — |
| `label` | string | нет | — |
| `from_version` | integer | нет | — |
| `to_version` | integer | нет | — |
| `config_version` | string | нет | — |
| `object_id` | uuid | нет | — |

```json
{"schema": 1, "action": "history.versions", "profile": "main-test", "params": {}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "offset": {
      "type": "integer",
      "minimum": 0,
      "maximum": 10000000
    },
    "limit": {
      "type": "integer",
      "minimum": 1,
      "maximum": 1000
    },
    "user": {
      "type": "string",
      "minLength": 1
    },
    "include_user_names": {
      "type": "boolean",
      "default": false
    },
    "date_from": {
      "type": "string",
      "minLength": 1,
      "format": "date"
    },
    "date_to": {
      "type": "string",
      "minLength": 1,
      "format": "date"
    },
    "label": {
      "type": "string",
      "minLength": 1
    },
    "from_version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    },
    "to_version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    },
    "config_version": {
      "type": "string"
    },
    "object_id": {
      "type": "string",
      "minLength": 1,
      "format": "uuid"
    }
  },
  "required": [
    "profile"
  ],
  "additionalProperties": false
}
```

</details>

## locks.list

Показывает захваты с фильтрами по владельцу или объекту.

MCP `crs_locks_list` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `offset` | integer | нет | — |
| `limit` | integer | нет | — |
| `user_id` | uuid | нет | — |
| `user_name` | string | нет | — |
| `include_user_names` | boolean | нет | `false` |
| `object_id` | uuid | нет | — |

```json
{"schema": 1, "action": "locks.list", "profile": "main-test", "params": {}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "offset": {
      "type": "integer",
      "minimum": 0,
      "maximum": 10000000
    },
    "limit": {
      "type": "integer",
      "minimum": 1,
      "maximum": 1000
    },
    "user_id": {
      "type": "string",
      "minLength": 1,
      "format": "uuid"
    },
    "user_name": {
      "type": "string",
      "minLength": 1,
      "description": "Exact repository login, case-insensitive."
    },
    "include_user_names": {
      "type": "boolean",
      "default": false
    },
    "object_id": {
      "type": "string",
      "minLength": 1,
      "format": "uuid"
    }
  },
  "required": [
    "profile"
  ],
  "additionalProperties": false
}
```

</details>

## locks.release_preview

Показывает состояние захвата без его снятия.

MCP `crs_locks_release_preview` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `object_id` | uuid | да | — |

```json
{"schema": 1, "action": "locks.release_preview", "profile": "main-test", "params": {"object_id": "00000000-0000-4000-8000-000000000001"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "object_id": {
      "type": "string",
      "minLength": 1,
      "format": "uuid"
    }
  },
  "required": [
    "profile",
    "object_id"
  ],
  "additionalProperties": false
}
```

</details>

## modules.prepare

Готовит локальный пакет существующего модуля без полной основы. Передайте SHA-256 прочитанного исходника.

MCP `crs_modules_prepare` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `object_id` | uuid | да | — |
| `module_path` | string | да | — |
| `source_file` | string | да | — |
| `expected_source_sha256` | string | да | — |
| `output_directory` | string | да | — |

```json
{"schema": 1, "action": "modules.prepare", "profile": "main-test", "params": {"object_id": "00000000-0000-4000-8000-000000000001", "module_path": "Ext/Module.bsl", "source_file": "Module.bsl", "expected_source_sha256": "0000000000000000000000000000000000000000000000000000000000000000", "output_directory": "packet"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "object_id": {
      "type": "string",
      "minLength": 1,
      "format": "uuid"
    },
    "module_path": {
      "type": "string",
      "minLength": 1
    },
    "source_file": {
      "type": "string",
      "minLength": 1
    },
    "expected_source_sha256": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{64}$"
    },
    "output_directory": {
      "type": "string",
      "minLength": 1
    }
  },
  "required": [
    "profile",
    "object_id",
    "module_path",
    "source_file",
    "expected_source_sha256",
    "output_directory"
  ],
  "additionalProperties": false
}
```

</details>

## modules.read

Возвращает текст BSL и source_sha256 без компилятора. Может сохранить файл.

MCP `crs_modules_read` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `object_id` | uuid | да | — |
| `module_path` | string | да | — |
| `output_file` | string | нет | — |

```json
{"schema": 1, "action": "modules.read", "profile": "main-test", "params": {"object_id": "00000000-0000-4000-8000-000000000001", "module_path": "Ext/Module.bsl"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "object_id": {
      "type": "string",
      "minLength": 1,
      "format": "uuid"
    },
    "module_path": {
      "type": "string",
      "minLength": 1
    },
    "output_file": {
      "type": "string",
      "minLength": 1
    }
  },
  "required": [
    "profile",
    "object_id",
    "module_path"
  ],
  "additionalProperties": false
}
```

</details>

## objects.describe

Возвращает описание, владельца и версию без загрузки тела и потоков.

MCP `crs_objects_describe` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `object_id` | uuid | да | — |

```json
{"schema": 1, "action": "objects.describe", "profile": "main-test", "params": {"object_id": "00000000-0000-4000-8000-000000000001"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "object_id": {
      "type": "string",
      "minLength": 1,
      "format": "uuid"
    }
  },
  "required": [
    "profile",
    "object_id"
  ],
  "additionalProperties": false
}
```

</details>

## objects.read

Читает нативные данные или XML и BSL. Для declaration_only нужен XML. Проверьте representation.status.

MCP `crs_objects_read` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `object_id` | uuid | да | — |
| `format` | `xml`, `native` | нет | `"xml"` |
| `scoped` | boolean | нет | `false` |
| `declaration_only` | boolean | нет | `false` |

```json
{"schema": 1, "action": "objects.read", "profile": "main-test", "params": {"object_id": "00000000-0000-4000-8000-000000000001"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "object_id": {
      "type": "string",
      "minLength": 1,
      "format": "uuid"
    },
    "format": {
      "type": "string",
      "enum": [
        "xml",
        "native"
      ],
      "default": "xml"
    },
    "scoped": {
      "type": "boolean",
      "default": false
    },
    "declaration_only": {
      "type": "boolean",
      "default": false
    }
  },
  "required": [
    "profile",
    "object_id"
  ],
  "additionalProperties": false
}
```

</details>

## objects.root_collections

Возвращает UUID объектов корня, версию и шаблон плана изменения состава.

MCP `crs_objects_root_collections` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |

```json
{"schema": 1, "action": "objects.root_collections", "profile": "main-test", "params": {}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    }
  },
  "required": [
    "profile"
  ],
  "additionalProperties": false
}
```

</details>

## objects.search

Находит описания по имени. Для следующей страницы используйте next_offset. Поиск не охватывает текст BSL.

MCP `crs_objects_search` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `query` | string | нет | — |
| `kind` | string | нет | — |
| `class_id` | uuid | нет | — |
| `offset` | integer | нет | — |
| `limit` | integer | нет | — |

```json
{"schema": 1, "action": "objects.search", "profile": "main-test", "params": {"kind": "CommonModule", "query": "Exchange", "limit": 10}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "query": {
      "type": "string"
    },
    "kind": {
      "type": "string",
      "minLength": 1
    },
    "class_id": {
      "type": "string",
      "minLength": 1,
      "format": "uuid"
    },
    "offset": {
      "type": "integer",
      "minimum": 0,
      "maximum": 10000000
    },
    "limit": {
      "type": "integer",
      "minimum": 1,
      "maximum": 1000
    }
  },
  "required": [
    "profile"
  ],
  "additionalProperties": false
}
```

</details>

## sessions.list

Возвращает пользователей и число сеансов. Можно включить отключённых пользователей.

MCP `crs_sessions_list` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `offset` | integer | нет | — |
| `limit` | integer | нет | — |
| `user_id` | uuid | нет | — |
| `user_name` | string | нет | — |
| `include_user_names` | boolean | нет | `false` |
| `include_offline` | boolean | нет | `false` |

```json
{"schema": 1, "action": "sessions.list", "profile": "main-test", "params": {}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "offset": {
      "type": "integer",
      "minimum": 0,
      "maximum": 10000000
    },
    "limit": {
      "type": "integer",
      "minimum": 1,
      "maximum": 1000
    },
    "user_id": {
      "type": "string",
      "minLength": 1,
      "format": "uuid"
    },
    "user_name": {
      "type": "string",
      "minLength": 1,
      "description": "Exact repository login, case-insensitive."
    },
    "include_user_names": {
      "type": "boolean",
      "default": false
    },
    "include_offline": {
      "type": "boolean",
      "default": false
    }
  },
  "required": [
    "profile"
  ],
  "additionalProperties": false
}
```

</details>

## users.apply

Применяет согласованное изменение. Для существующего пользователя передайте before из плана в expected.

MCP `crs_users_apply` · `--allow-user-writes` · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `operation` | `create`, `update`, `delete`, `restore` | да | — |
| `user_id` | uuid | нет | — |
| `name` | string | нет | — |
| `role` | `read_only`, `developer`, `developer_extended`, `admin` | нет | — |
| `password_env` | string | нет | — |
| `password_prompt` | `true` | нет | — |
| `execute` | `true` | да | — |
| `expected` | object | нет | — |

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "operation": {
      "type": "string",
      "enum": [
        "create",
        "update",
        "delete",
        "restore"
      ]
    },
    "user_id": {
      "type": "string",
      "minLength": 1,
      "format": "uuid"
    },
    "name": {
      "type": "string",
      "minLength": 1
    },
    "role": {
      "type": "string",
      "enum": [
        "read_only",
        "developer",
        "developer_extended",
        "admin"
      ]
    },
    "password_env": {
      "type": "string",
      "minLength": 1,
      "description": "Name of an environment variable inherited by the server; never a password."
    },
    "password_prompt": {
      "type": "boolean",
      "const": true,
      "description": "Prompt locally at apply time for a new password. Default on create without password_env. On update omit both to keep the current password. Mutually exclusive with password_env."
    },
    "execute": {
      "type": "boolean",
      "const": true
    },
    "expected": {
      "type": "object",
      "properties": {
        "id": {
          "type": "string",
          "minLength": 1,
          "format": "uuid"
        },
        "name": {
          "type": "string"
        },
        "role": {
          "type": "string"
        },
        "rights": {
          "type": "string"
        },
        "deleted": {
          "type": "boolean"
        }
      },
      "required": [
        "id",
        "name",
        "role",
        "rights",
        "deleted"
      ],
      "additionalProperties": false
    }
  },
  "required": [
    "profile",
    "operation",
    "execute"
  ],
  "additionalProperties": false
}
```

</details>

## users.copy.apply

Копирует согласованных пользователей с паролями и правами в хранилище получателя.

MCP `crs_users_copy_apply` · `--allow-user-writes` · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `source_profile` | string | да | — |
| `approved_plan_sha256` | string | да | — |
| `execute` | `true` | да | — |

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "source_profile": {
      "type": "string",
      "minLength": 1
    },
    "approved_plan_sha256": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{64}$"
    },
    "execute": {
      "type": "boolean",
      "const": true
    }
  },
  "required": [
    "profile",
    "source_profile",
    "approved_plan_sha256",
    "execute"
  ],
  "additionalProperties": false
}
```

</details>

## users.copy.plan

Показывает кандидатов, пропущенные логины и SHA-256 плана. Выберите профиль получателя.

MCP `crs_users_copy_plan` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `source_profile` | string | да | — |

```json
{"schema": 1, "action": "users.copy.plan", "profile": "main-test", "params": {"source_profile": "main-dev"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "source_profile": {
      "type": "string",
      "minLength": 1
    }
  },
  "required": [
    "profile",
    "source_profile"
  ],
  "additionalProperties": false
}
```

</details>

## users.list

Возвращает логины, идентификаторы, роли, права и признак удаления без паролей.

MCP `crs_users_list` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |

```json
{"schema": 1, "action": "users.list", "profile": "main-test", "params": {}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    }
  },
  "required": [
    "profile"
  ],
  "additionalProperties": false
}
```

</details>

## users.plan

Показывает состояние до и после изменения. Для создания нужно name, для остальных действий — user_id. Для смены пароля через окно укажите password_prompt=true.

MCP `crs_users_plan` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `operation` | `create`, `update`, `delete`, `restore` | да | — |
| `user_id` | uuid | нет | — |
| `name` | string | нет | — |
| `role` | `read_only`, `developer`, `developer_extended`, `admin` | нет | — |
| `password_env` | string | нет | — |
| `password_prompt` | `true` | нет | — |

```json
{"schema": 1, "action": "users.plan", "profile": "main-test", "params": {"operation": "create", "role": "read_only", "name": "reader"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "operation": {
      "type": "string",
      "enum": [
        "create",
        "update",
        "delete",
        "restore"
      ]
    },
    "user_id": {
      "type": "string",
      "minLength": 1,
      "format": "uuid"
    },
    "name": {
      "type": "string",
      "minLength": 1
    },
    "role": {
      "type": "string",
      "enum": [
        "read_only",
        "developer",
        "developer_extended",
        "admin"
      ]
    },
    "password_env": {
      "type": "string",
      "minLength": 1,
      "description": "Name of an environment variable inherited by the server; never a password."
    },
    "password_prompt": {
      "type": "boolean",
      "const": true,
      "description": "Prompt locally at apply time for a new password. Default on create without password_env. On update omit both to keep the current password. Mutually exclusive with password_env."
    }
  },
  "required": [
    "profile",
    "operation"
  ],
  "additionalProperties": false
}
```

</details>

## workspace.cleanup

Проверяет устаревшие поколения и незавершённую очистку подтверждённых точек. Для удаления нужен plan_sha256 из просмотра и dry_run=false.

MCP `crs_workspace_cleanup` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `dry_run` | boolean | нет | `true` |
| `plan_sha256` | string | нет | — |

```json
{"schema": 1, "action": "workspace.cleanup", "profile": "test", "params": {}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "dry_run": {
      "type": "boolean",
      "default": true
    },
    "plan_sha256": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{64}$"
    }
  },
  "required": [
    "profile"
  ],
  "additionalProperties": false
}
```

</details>

## workspace.close

Проверяет чистоту задачи. Для закрытия передайте expected_task_commit из просмотра и dry_run=false.

MCP `crs_workspace_close` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `task` | string | да | — |
| `dry_run` | boolean | нет | `true` |
| `expected_commit` | string | нет | — |
| `expected_task_commit` | string | нет | — |

```json
{"schema": 1, "action": "workspace.close", "profile": "test", "params": {"task": "Issue-42"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "task": {
      "type": "string",
      "minLength": 1,
      "maxLength": 80
    },
    "dry_run": {
      "type": "boolean",
      "default": true
    },
    "expected_commit": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{40}$"
    },
    "expected_task_commit": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{40}$"
    }
  },
  "required": [
    "profile",
    "task"
  ],
  "additionalProperties": false
}
```

</details>

## workspace.compact

Оценивает уплотнение SQLite. Для применения нужен plan_sha256 из просмотра и dry_run=false.

MCP `crs_workspace_compact` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `database` | `workspace`, `native` | нет | `"workspace"` |
| `dry_run` | boolean | нет | `true` |
| `plan_sha256` | string | нет | — |

```json
{"schema": 1, "action": "workspace.compact", "profile": "test", "params": {}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "database": {
      "type": "string",
      "enum": [
        "workspace",
        "native"
      ],
      "default": "workspace"
    },
    "dry_run": {
      "type": "boolean",
      "default": true
    },
    "plan_sha256": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{64}$"
    }
  },
  "required": [
    "profile"
  ],
  "additionalProperties": false
}
```

</details>

## workspace.create

Открывает компактную рабочую копию от снимка среды. Правьте файлы в entry.

MCP `crs_workspace_create` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `task` | string | да | — |
| `paths` | array | да | — |
| `expected_commit` | string | нет | — |

```json
{"schema": 1, "action": "workspace.create", "profile": "test", "params": {"task": "Issue-42", "paths": ["src/cf/CommonModules/Exchange/Ext/Module.bsl"]}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "task": {
      "type": "string",
      "minLength": 1,
      "maxLength": 80
    },
    "paths": {
      "type": "array",
      "minItems": 1,
      "uniqueItems": true,
      "items": {
        "type": "string",
        "minLength": 1
      }
    },
    "expected_commit": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{40}$"
    }
  },
  "required": [
    "profile",
    "task",
    "paths"
  ],
  "additionalProperties": false
}
```

</details>

## workspace.diagnostics

Сравнивает диагностики, показывает состав модулей, сохранённые отчёты и группы замечаний с учётом отбора по поддержке.

MCP `crs_workspace_diagnostics` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `offset` | integer | нет | — |
| `limit` | integer | нет | — |
| `component` | string | нет | — |
| `from_version` | integer | нет | — |
| `to_version` | integer | нет | — |
| `view` | `changes`, `reports`, `groups`, `scope` | нет | `"changes"` |
| `exclude_vendor_locked` | boolean | нет | — |
| `only_grouped` | boolean | нет | — |
| `reports` | array | нет | — |
| `commit` | string | нет | — |
| `from_commit` | string | нет | — |

```json
{"schema": 1, "action": "workspace.diagnostics", "profile": "test", "params": {}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "offset": {
      "type": "integer",
      "minimum": 0,
      "maximum": 10000000
    },
    "limit": {
      "type": "integer",
      "minimum": 1,
      "maximum": 1000
    },
    "component": {
      "type": "string",
      "minLength": 1
    },
    "from_version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    },
    "to_version": {
      "type": "integer",
      "minimum": 1,
      "maximum": 2147483647
    },
    "view": {
      "type": "string",
      "enum": [
        "changes",
        "reports",
        "groups",
        "scope"
      ],
      "default": "changes",
      "description": "Use scope with one component to preview module support without running an analyzer."
    },
    "exclude_vendor_locked": {
      "type": "boolean",
      "description": "Override the environment filter for locked supplier objects."
    },
    "only_grouped": {
      "type": "boolean",
      "description": "Show only groups containing several analyzers."
    },
    "reports": {
      "type": "array",
      "items": {
        "type": "string",
        "minLength": 1,
        "pattern": "^[0-9a-f]{64}$"
      },
      "minItems": 2,
      "maxItems": 8,
      "uniqueItems": true
    },
    "commit": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{40}$"
    },
    "from_commit": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{40}$"
    }
  },
  "required": [
    "profile"
  ],
  "additionalProperties": false
}
```

</details>

## workspace.diff

Сверяет задачу с основой и возвращает файлы, diff и diff_sha256. При needs_update обновите задачу.

MCP `crs_workspace_diff` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `task` | string | да | — |
| `sync` | boolean | нет | `true` |
| `expected_commit` | string | нет | — |
| `expected_task_commit` | string | нет | — |

```json
{"schema": 1, "action": "workspace.diff", "profile": "test", "params": {"task": "Issue-42"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "task": {
      "type": "string",
      "minLength": 1,
      "maxLength": 80
    },
    "sync": {
      "type": "boolean",
      "default": true
    },
    "expected_commit": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{40}$"
    },
    "expected_task_commit": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{40}$"
    }
  },
  "required": [
    "profile",
    "task"
  ],
  "additionalProperties": false
}
```

</details>

## workspace.edit

Добавляет пути и необходимые декларации в существующую задачу.

MCP `crs_workspace_edit` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `task` | string | да | — |
| `paths` | array | да | — |
| `expected_commit` | string | нет | — |
| `expected_task_commit` | string | нет | — |

```json
{"schema": 1, "action": "workspace.edit", "profile": "test", "params": {"task": "Issue-42", "paths": ["src/cf/Catalogs/Items.xml"]}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "task": {
      "type": "string",
      "minLength": 1,
      "maxLength": 80
    },
    "paths": {
      "type": "array",
      "minItems": 1,
      "uniqueItems": true,
      "items": {
        "type": "string",
        "minLength": 1
      }
    },
    "expected_commit": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{40}$"
    },
    "expected_task_commit": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{40}$"
    }
  },
  "required": [
    "profile",
    "task",
    "paths"
  ],
  "additionalProperties": false
}
```

</details>

## workspace.export_cf

Собирает полные CF и CFE для сравнения в Конфигураторе. Требуется просмотренный diff задачи.

MCP `crs_workspace_export_cf` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `task` | string | да | — |
| `component` | string | нет | — |
| `expected_diff_sha256` | string | да | — |
| `output_directory` | string | да | — |

```json
{"schema": 1, "action": "workspace.export_cf", "profile": "test", "params": {"task": "Issue-42", "expected_diff_sha256": "0000000000000000000000000000000000000000000000000000000000000000", "output_directory": "review"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "task": {
      "type": "string",
      "minLength": 1,
      "maxLength": 80
    },
    "component": {
      "type": "string",
      "minLength": 1
    },
    "expected_diff_sha256": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{64}$"
    },
    "output_directory": {
      "type": "string",
      "minLength": 1
    }
  },
  "required": [
    "profile",
    "task",
    "expected_diff_sha256",
    "output_directory"
  ],
  "additionalProperties": false
}
```

</details>

## workspace.init

Обновляет основу основной конфигурации и связанную среду через sync_environment.

MCP `crs_workspace_init` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `allow_partial` | boolean | нет | — |
| `commit_mode` | `per_revision`, `combined` | нет | — |

```json
{"schema": 1, "action": "workspace.init", "profile": "main-test", "params": {}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "allow_partial": {
      "type": "boolean"
    },
    "commit_mode": {
      "type": "string",
      "enum": [
        "per_revision",
        "combined"
      ]
    }
  },
  "required": [
    "profile"
  ],
  "additionalProperties": false
}
```

</details>

## workspace.instructions

Формирует инструкции для работы в задаче без установки файлов.

MCP `crs_workspace_instructions` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `interface` | `cli`, `mcp`, `both` | нет | `"both"` |

```json
{"schema": 1, "action": "workspace.instructions", "profile": "test", "params": {}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "interface": {
      "type": "string",
      "enum": [
        "cli",
        "mcp",
        "both"
      ],
      "default": "both"
    }
  },
  "required": [
    "profile"
  ],
  "additionalProperties": false
}
```

</details>

## workspace.prepare

Готовит пакет одного компонента по diff_sha256. При нескольких компонентах укажите component.

MCP `crs_workspace_prepare` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `task` | string | да | — |
| `component` | string | нет | — |
| `expected_diff_sha256` | string | да | — |
| `output_directory` | string | да | — |
| `base_cfe` | string | нет | — |
| `main_cf` | string | нет | — |

```json
{"schema": 1, "action": "workspace.prepare", "profile": "test", "params": {"task": "Issue-42", "expected_diff_sha256": "0000000000000000000000000000000000000000000000000000000000000000", "output_directory": "packet"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "task": {
      "type": "string",
      "minLength": 1,
      "maxLength": 80
    },
    "component": {
      "type": "string",
      "minLength": 1
    },
    "expected_diff_sha256": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{64}$"
    },
    "output_directory": {
      "type": "string",
      "minLength": 1
    },
    "base_cfe": {
      "type": "string",
      "minLength": 1
    },
    "main_cf": {
      "type": "string",
      "minLength": 1
    }
  },
  "required": [
    "profile",
    "task",
    "expected_diff_sha256",
    "output_directory"
  ],
  "additionalProperties": false
}
```

</details>

## workspace.refresh

Обновляет нативную основу. Для расширения нужны base_cfe и output_file. Для CF доступен предварительный расчёт.

MCP `crs_workspace_refresh` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `source_cache` | string | нет | — |
| `plan_only` | boolean | нет | — |
| `materialize_cf` | boolean | нет | — |
| `base_cfe` | string | нет | — |
| `output_file` | string | нет | — |
| `source_archive` | string | нет | — |

```json
{"schema": 1, "action": "workspace.refresh", "profile": "main-test", "params": {"plan_only": true}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "source_cache": {
      "type": "string",
      "minLength": 1
    },
    "plan_only": {
      "type": "boolean"
    },
    "materialize_cf": {
      "type": "boolean"
    },
    "base_cfe": {
      "type": "string",
      "minLength": 1
    },
    "output_file": {
      "type": "string",
      "minLength": 1
    },
    "source_archive": {
      "type": "string",
      "minLength": 1
    }
  },
  "required": [
    "profile"
  ],
  "additionalProperties": false
}
```

</details>

## workspace.status

Проверяет локальную готовность. Для сверки с 1С передайте check_remote=true. Передайте last_sync_only=true для чтения прогресса sync_progress, последних замеров sync_history и результата last_sync без обхода среды.

MCP `crs_workspace_status` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `task` | string | нет | — |
| `check_remote` | boolean | нет | `false` |
| `last_sync_only` | boolean | нет | `false` |
| `preview_cleanup` | boolean | нет | `false` |

```json
{"schema": 1, "action": "workspace.status", "profile": "test", "params": {}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "task": {
      "type": "string",
      "minLength": 1,
      "maxLength": 80
    },
    "check_remote": {
      "type": "boolean",
      "default": false
    },
    "last_sync_only": {
      "type": "boolean",
      "default": false
    },
    "preview_cleanup": {
      "type": "boolean",
      "default": false
    }
  },
  "required": [
    "profile"
  ],
  "additionalProperties": false
}
```

</details>

## workspace.storage

Считает занятое место с учётом общих данных проекта и показывает количество ссылок и квитанций синхронизации.

MCP `crs_workspace_storage` · Чтение · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `scope` | `project`, `environment` | нет | `"project"` |

```json
{"schema": 1, "action": "workspace.storage", "profile": "test", "params": {}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "scope": {
      "type": "string",
      "enum": [
        "project",
        "environment"
      ],
      "default": "project"
    }
  },
  "required": [
    "profile"
  ],
  "additionalProperties": false
}
```

</details>

## workspace.sync

Сравнивает версии компонентов с зеркалом. При dry_run=false публикует обновление в локальном Git.

MCP `crs_workspace_sync` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `dry_run` | boolean | нет | `true` |
| `expected_commit` | string | нет | — |
| `commit_mode` | `per_revision`, `combined` | нет | — |

```json
{"schema": 1, "action": "workspace.sync", "profile": "test", "params": {}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "dry_run": {
      "type": "boolean",
      "default": true
    },
    "expected_commit": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{40}$"
    },
    "commit_mode": {
      "type": "string",
      "enum": [
        "per_revision",
        "combined"
      ]
    }
  },
  "required": [
    "profile"
  ],
  "additionalProperties": false
}
```

</details>

## workspace.transfer

Показывает перенос отдельных помещений автора в целевую среду. Для применения нужен expected_transfer_sha256 из просмотра.

MCP `crs_workspace_transfer` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `task` | string | да | — |
| `source_environment` | string | да | — |
| `user` | string | да | — |
| `since` | string | да | — |
| `until` | string | да | — |
| `component` | string | нет | — |
| `dry_run` | boolean | нет | `true` |
| `expected_commit` | string | нет | — |
| `expected_transfer_sha256` | string | нет | — |

```json
{"schema": 1, "action": "workspace.transfer", "profile": "test", "params": {"task": "Issue-42", "source_environment": "dev", "user": "developer", "since": "2026-01-01T00:00:00", "until": "2026-01-08T00:00:00"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "task": {
      "type": "string",
      "minLength": 1,
      "maxLength": 80
    },
    "source_environment": {
      "type": "string",
      "minLength": 1
    },
    "user": {
      "type": "string",
      "minLength": 1
    },
    "since": {
      "type": "string",
      "minLength": 1
    },
    "until": {
      "type": "string",
      "minLength": 1
    },
    "component": {
      "type": "string",
      "minLength": 1
    },
    "dry_run": {
      "type": "boolean",
      "default": true
    },
    "expected_commit": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{40}$"
    },
    "expected_transfer_sha256": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{64}$"
    }
  },
  "required": [
    "profile",
    "task",
    "source_environment",
    "user",
    "since",
    "until"
  ],
  "additionalProperties": false
}
```

</details>

## workspace.update

Показывает входящие изменения и конфликты. Применение требует dry_run=false.

MCP `crs_workspace_update` · Локально · [Указатель](#указатель)

| Поле | Тип | Обязательно | По умолчанию |
| --- | --- | --- | --- |
| `profile` | string | да | — |
| `task` | string | да | — |
| `dry_run` | boolean | нет | `true` |
| `sync` | boolean | нет | `true` |
| `expected_commit` | string | нет | — |
| `expected_task_commit` | string | нет | — |

```json
{"schema": 1, "action": "workspace.update", "profile": "test", "params": {"task": "Issue-42"}}
```

<details><summary>Схема аргументов MCP</summary>

```json
{
  "type": "object",
  "properties": {
    "profile": {
      "type": "string",
      "minLength": 1
    },
    "task": {
      "type": "string",
      "minLength": 1,
      "maxLength": 80
    },
    "dry_run": {
      "type": "boolean",
      "default": true
    },
    "sync": {
      "type": "boolean",
      "default": true
    },
    "expected_commit": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{40}$"
    },
    "expected_task_commit": {
      "type": "string",
      "minLength": 1,
      "pattern": "^[0-9a-f]{40}$"
    }
  },
  "required": [
    "profile",
    "task"
  ],
  "additionalProperties": false
}
```

</details>
