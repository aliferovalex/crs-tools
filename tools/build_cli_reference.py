"""Render the shared public JSON CLI and MCP reference, without opening a profile."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from crs_tools.agent import cli, mcp

OUTPUT = ROOT / "docs" / "cli.md"
# Human guidance only. The argument lists, permissions and tool names come from CRS.
RESULTS = {
    "connect": "Проверяет вход и возвращает текущую версию хранилища.",
    "objects.search": "Находит описания по имени. Для следующей страницы используйте next_offset. Поиск не охватывает текст BSL.",
    "objects.describe": "Возвращает описание, владельца и версию без загрузки тела и потоков.",
    "objects.root_collections": "Возвращает UUID объектов корня, версию и шаблон плана изменения состава.",
    "objects.read": "Читает нативные данные или XML и BSL. Для declaration_only нужен XML. Проверьте representation.status.",
    "modules.read": "Возвращает текст BSL и source_sha256 без компилятора. Может сохранить файл.",
    "modules.prepare": "Готовит локальный пакет существующего модуля без полной основы. Передайте SHA-256 прочитанного исходника.",
    "history.versions": "Отбирает версии по периоду, автору, метке или объекту.",
    "history.labels": "Возвращает страницу меток хранилища.",
    "history.object": "Возвращает историю указанного UUID.",
    "history.compare": "Сравнивает версии постранично. Для сравнения модулей без выгрузки XML укажите content=native.",
    "history.compare_object": "Сравнивает один объект в двух версиях. Для BSL укажите format=native и проверьте streams[].bsl.",
    "history.export_cf": "Сохраняет полный исторический CF в новый файл и возвращает SHA-256.",
    "history.label.plan": "Показывает состояние метки до и после изменения и отпечаток плана.",
    "history.label.apply": "Применяет подтверждённое изменение метки и перечитывает результат.",
    "history.maintenance_preview": "Оценивает затронутые версии для отката, сокращения или объединения истории. Только просмотр.",
    "history.restore_module": "Готовит diff и пакет восстановления текста модуля из выбранной версии.",
    "history.restore_object": "Готовит восстановление файлов существующего объекта из истории.",
    "history.restore_objects": "Готовит единый пакет восстановления существующих объектов. Нужны как минимум два разных UUID.",
    "history.recreate_objects": "Готовит воссоздание удалённых объектов с прежними UUID у текущих владельцев.",
    "locks.list": "Показывает захваты с фильтрами по владельцу или объекту.",
    "locks.release_preview": "Показывает состояние захвата без его снятия.",
    "sessions.list": "Возвращает пользователей и число сеансов. Можно включить отключённых пользователей.",
    "workspace.status": "Проверяет локальную готовность. Для сверки с 1С передайте check_remote=true. Передайте last_sync_only=true для чтения прогресса sync_progress, последних замеров sync_history и результата last_sync без обхода среды.",
    "workspace.instructions": "Формирует инструкции для работы в задаче без установки файлов.",
    "workspace.init": "Обновляет основу основной конфигурации и связанную среду через sync_environment.",
    "workspace.refresh": "Обновляет нативную основу. Для расширения нужны base_cfe и output_file. Для CF доступен предварительный расчёт.",
    "workspace.sync": "Сравнивает версии компонентов с зеркалом. При dry_run=false публикует обновление в локальном Git.",
    "workspace.create": "Открывает компактную рабочую копию от снимка среды. Правьте файлы в entry.",
    "workspace.edit": "Добавляет пути и необходимые декларации в существующую задачу.",
    "workspace.update": "Показывает входящие изменения и конфликты. Применение требует dry_run=false.",
    "workspace.diff": "Сверяет задачу с основой и возвращает файлы, diff и diff_sha256. При needs_update обновите задачу.",
    "workspace.transfer": "Показывает перенос отдельных помещений автора в целевую среду. Для применения нужен expected_transfer_sha256 из просмотра.",
    "workspace.export_cf": "Собирает полные CF и CFE для сравнения в Конфигураторе. Требуется просмотренный diff задачи.",
    "workspace.prepare": "Готовит пакет одного компонента по diff_sha256. При нескольких компонентах укажите component.",
    "workspace.close": "Проверяет чистоту задачи. Для закрытия передайте expected_task_commit из просмотра и dry_run=false.",
    "workspace.storage": "Считает занятое место с учётом общих данных проекта и показывает количество ссылок и квитанций синхронизации.",
    "workspace.cleanup": "Проверяет устаревшие поколения и незавершённую очистку подтверждённых точек. Для удаления нужен plan_sha256 из просмотра и dry_run=false.",
    "workspace.compact": "Оценивает уплотнение SQLite. Для применения нужен plan_sha256 из просмотра и dry_run=false.",
    "workspace.diagnostics": "Сравнивает диагностики, показывает состав модулей, сохранённые отчёты и группы замечаний с учётом отбора по поддержке.",
    "changes.prepare": "Готовит пакет из правок XML. Для полной основы нужен baseline_directory, для адресной правки — object_id и expected_version, для расширения — base_cfe.",
    "changes.plan": "Проверяет пакет, версии и захваты. Возвращает plan_file и plan_sha256 для подтверждения.",
    "changes.status": "Читает журнал и состояние операции без повторной отправки пакета.",
    "changes.commit": "Выполняет одну подтверждённую попытку помещения с проверкой результата.",
    "changes.cleanup": "Завершает подтверждённую операцию по журналу. Может снять захваты операции и установить согласованную метку.",
    "users.list": "Возвращает логины, идентификаторы, роли, права и признак удаления без паролей.",
    "auth.set_password": "Открывает локальное окно сохранения пароля подключения для профиля Windows. Запись требует отдельного подтверждения в окне.",
    "users.plan": "Показывает состояние до и после изменения. Для создания нужно name, для остальных действий — user_id. Для смены пароля через окно укажите password_prompt=true.",
    "users.apply": "Применяет согласованное изменение. Для существующего пользователя передайте before из плана в expected.",
    "users.copy.plan": "Показывает кандидатов, пропущенные логины и SHA-256 плана. Выберите профиль получателя.",
    "users.copy.apply": "Копирует согласованных пользователей с паролями и правами в хранилище получателя.",
}

UUID = "00000000-0000-4000-8000-000000000001"
MODULE = "src/cf/CommonModules/Exchange/Ext/Module.bsl"
SAMPLES = {
    "object_id": UUID, "object_ids": [UUID, "00000000-0000-4000-8000-000000000002"],
    "version": 10, "before_version": 10,
    "after_version": 11, "name": "Review", "task": "Issue-42", "paths": [MODULE],
    "user": "developer", "source_environment": "dev", "source_profile": "main-dev",
    "since": "2026-01-01T00:00:00", "until": "2026-01-08T00:00:00",
    "output_file": "review.cf", "output_directory": "packet", "directory": "edited",
    "module_path": "Ext/Module.bsl", "source_file": "Module.bsl",
    "prepared_directory": "packet", "comment": "Обновление обмена",
    "plan_file": "plan.json", "plan_sha256": "0" * 64,
    "expected_source_sha256": "0" * 64, "expected_diff_sha256": "0" * 64,
}
EXAMPLES = {
    "auth.set_password": {"execute": True},
    "objects.search": {"kind": "CommonModule", "query": "Exchange", "limit": 10},
    "history.label.plan": {"operation": "create"},
    "history.maintenance_preview": {"operation": "rollback", "version": 10},
    "users.plan": {"operation": "create", "role": "read_only", "name": "reader"},
    "changes.prepare": {"object_id": UUID, "expected_version": 10},
    "workspace.edit": {"paths": ["src/cf/Catalogs/Items.xml"]},
    "workspace.refresh": {"plan_only": True},
    "workspace.export_cf": {"output_directory": "review"},
}


def example(action, schema):
    overrides = EXAMPLES.get(action, {})
    params = {k: SAMPLES[k] for k in schema["required"] if k != "profile" and k not in overrides}
    params.update(overrides)
    environment = action.startswith("workspace.") and action not in ("workspace.init", "workspace.refresh")
    return dict(schema=1, action=action, profile="test" if environment else "main-test", params=params)


HEADER = """# Справочник JSON CLI и MCP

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
| --- | --- | --- |"""


def render():
    tools = mcp.tool_definitions(True, True)
    default = mcp.tool_definitions()
    users = mcp.tool_definitions(allow_user_writes=True)
    configuration = mcp.tool_definitions(allow_configuration_writes=True)
    if set(RESULTS) != set(cli.ACTIONS):
        raise ValueError(f"Обновите описания действий: {sorted(set(RESULTS) ^ set(cli.ACTIONS))}")
    index, sections = [HEADER], []
    for name in sorted(tools):
        tool = tools[name]
        action = mcp.TOOL_ACTIONS[name]
        schema = tool["inputSchema"]
        if name in default:
            access = "Чтение" if tool["annotations"]["readOnlyHint"] else "Локально"
        elif name in users:
            access = "`--allow-user-writes`"
        elif name in configuration:
            access = "`--allow-configuration-writes`"
        else:
            raise ValueError(action)
        index.append(f"| [`{action}`](#{action.replace('.', '')}) | `{name}` | {access} |")
        sections.extend(["", f"## {action}", "", RESULTS[action], "",
                         f"MCP `{name}` · {access} · [Указатель](#указатель)", "",
                         "| Поле | Тип | Обязательно | По умолчанию |", "| --- | --- | --- | --- |"])
        for key, field in schema["properties"].items():
            required = "да" if key in schema["required"] else "нет"
            kind = field.get("format", field["type"])
            if "enum" in field:
                kind = ", ".join(f"`{item}`" for item in field["enum"])
            if "const" in field:
                kind = f"`{json.dumps(field['const'])}`"
            value = f"`{json.dumps(field['default'], ensure_ascii=False)}`" if "default" in field else "—"
            sections.append(f"| `{key}` | {kind} | {required} | {value} |")
        if name in default:
            request = example(action, schema)
            sections.extend(["", "```json", json.dumps(request, ensure_ascii=False), "```"])
        sections.extend(["", "<details><summary>Схема аргументов MCP</summary>", "", "```json",
                         json.dumps(schema, indent=2, ensure_ascii=False), "```", "", "</details>"])
    return "\n".join(index + sections) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Проверить без перезаписи")
    args = parser.parse_args()
    content = render()
    if args.check:
        if not OUTPUT.exists() or OUTPUT.read_text(encoding="utf-8") != content:
            parser.error("Обновите справочник командой python tools/build_cli_reference.py")
    else:
        OUTPUT.write_bytes(content.encode("utf-8"))


if __name__ == "__main__":
    main()
