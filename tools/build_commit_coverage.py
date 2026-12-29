"""Строит документы покрытия из карты XML и проверенных результатов опытов."""
import argparse
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
SCHEMA = ROOT / "src/crs_tools/metadata/metadata_structure_221.json"
REGISTRY = DOCS / "coverage/evidence.json"
OPERATIONS = {
    "create": "Создание", "edit": "Правка", "rename": "Имя", "delete": "Удаление",
    "resource": "Ресурс", "replace": "Замена UUID", "order": "Порядок",
    "adopt": "Заимствование", "release": "Снятие", "children": "Свои дети",
}
COMMON = ("create", "edit", "rename", "delete", "resource", "replace", "order")
SCOPES = {"CF": COMMON, "CFE": COMMON,
          "adopted": ("adopt", "edit", "rename", "release", "resource", "children")}
TITLES = {"CF": "Основная конфигурация", "CFE": "Собственные объекты CFE",
          "adopted": "Заимствованные объекты CFE"}
LEVELS = {
    "С": "Пакет CRS принят хранилищем, результат проверен на сервере.",
    "П": "Локальный пакет CRS или подготовка на воспроизведённых данных.",
    "К": "Нативный запрос Конфигуратора. Сам по себе не подтверждает отправку пакета CRS.",
    "Н": "Чтение, структура или открытие файла без подтверждения пакета.",
    "Г": "Гипотеза по аналогии. Требует отдельной проверки.",
    "О": "Известное ограничение в условиях указанного опыта.",
    "н/п": "Операция неприменима.",
}
BANNER = "<!-- Генератор: python tools/build_commit_coverage.py. Источник: docs/coverage/evidence.json -->"
LIMITS_START = "<!-- BEGIN generated: coverage-limitations -->"
LIMITS_END = "<!-- END generated: coverage-limitations -->"
NAV = ("[Обзор и обозначения](../commit-coverage.md) · [CF](configuration.md) · "
       "[CFE](extensions.md) · [Механизмы](mechanisms.md) · [Реестр](evidence.json)")


def anchors(text):
    for line in text.splitlines():
        if line.startswith("#"):
            yield "".join(c for c in line.lstrip("# ").lower()
                          if c in " -_" or unicodedata.category(c)[0] not in "PS").replace(" ", "-")
        yield from re.findall(r'<a (?:id|name)="([^"]+)"', line)


def load_evidence(data, classes, research):
    if not data["evidence"]:
        raise ValueError("Реестр подтверждений пуст")
    cells, rules, sources = defaultdict(dict), {}, {}

    def evidence(row):
        source = row["source"]
        if not re.fullmatch(r"[a-z0-9-]+#[\w-]+", source):
            raise ValueError(f"Недопустимый источник {source}")
        name, fragment = source.split("#")
        if name not in sources:
            sources[name] = Counter(anchors((research / (name + ".md")).read_text(encoding="utf-8")))
        if sources[name][fragment] != 1:
            raise ValueError(f"Нет однозначного якоря {source}")
        keys = row["classes"]
        if not isinstance(keys, list) or not keys or not set(keys) <= classes:
            raise ValueError(f"Неизвестный или пустой набор классов {keys}")
        return name + ".md#" + fragment

    for row in data["platform"]:
        target = evidence(row)
        if not any((row["own"], row["adopted"])) or any(
                value is not None and (not isinstance(value, str) or not value.strip() or "|" in value)
                for value in (row["own"], row["adopted"])):
            raise ValueError(f"Неверное условие платформы {target}")
        for key in row["classes"]:
            if key in rules:
                raise ValueError(f"Повтор условий платформы для {key}")
            rules[key] = (row["own"], row["adopted"], target)

    for row in data["evidence"]:
        target = evidence(row)
        scope, ops, level = row["scope"], row["operations"], row["level"]
        if scope not in SCOPES or not isinstance(ops, list) or not ops or not set(ops) <= set(SCOPES[scope]):
            raise ValueError(f"Неверная область или операция {scope} {ops}")
        note = row.get("note", "")
        if (not isinstance(note, str) or level not in LEVELS
                or (level in ("Г", "О", "К") and not note.strip())):
            raise ValueError(f"Неверная оценка или отсутствует пояснение {level} {target}")
        for key in row["classes"]:
            for op in ops:
                cell = cells[scope, key, op]
                if level in cell or "н/п" in cell or (cell and level == "н/п"):
                    raise ValueError(f"Повтор или противоречие {scope} {key} {op} {level}")
                cell[level] = (target, note)
    return cells, rules


def table(columns):
    return ["| " + " | ".join(columns) + " |", "| " + " | ".join(["---"] * len(columns)) + " |"]


def mark(cell, research="../research/"):
    return " ".join(f"[{level}]({research}{cell[level][0]})"
                    for level in LEVELS if level in cell) or "—"


def limitation_page(text, cells):
    """Replace only the bounded matrix excerpt, keeping the manual guide intact."""
    lines = text.splitlines(keepends=True)
    markers = [(i, line.rstrip("\r\n")) for i, line in enumerate(lines)
               if line.rstrip("\r\n") in (LIMITS_START, LIMITS_END)]
    if [marker for _, marker in markers] != [LIMITS_START, LIMITS_END]:
        raise ValueError("Проверьте границы таблицы в limitations.md")
    (start, _), (end, _) = markers
    newline = lines[start][len(LIMITS_START):]
    rows = []
    for (scope, key, op), cell in sorted(cells.items()):
        if "О" not in cell:
            continue
        target, note = cell["О"]
        note = " ".join(note.splitlines()).replace("|", "&#124;")
        others = mark({k: v for k, v in cell.items() if k != "О"}, "research/")
        rows.append(f"| {TITLES[scope]} | `{key}` | {OPERATIONS[op]} | "
                    f"{note} [Опыт](research/{target}) | {others} |")
    block = [BANNER, ""]
    if rows:
        block += table(["Область", "Класс", "Операция", "Условия ограничения", "Другие оценки"]) + rows
    else:
        block.append("В реестре нет отметок «О». Это не подтверждает поддержку всех операций.")
    return "".join(lines[:start + 1]) + newline.join([*block, "", ""]) + "".join(lines[end:])


def class_tables(scope, groups, cells, rules):
    lines = ["## " + TITLES[scope], ""]
    if scope == "adopted":
        lines += ["Снятие удаляет заимствование из расширения. Свои дети — добавление собственных "
                  "элементов к заимствованному владельцу. Операции над полями проверяйте также у владельца.", ""]
    ops = SCOPES[scope]
    captions = [OPERATIONS[op] for op in ops]
    if scope != "CF":
        captions.insert(0, "Платформа")
    for group, keys in groups:
        lines += ["### " + group, ""] + table(["Класс", *captions])
        for key in keys:
            fields = [mark(cells.get((scope, key, op), {})) for op in ops]
            if scope != "CF":
                own, adopted, source = rules.get(key, (None, None, None))
                support = own if scope == "CFE" else adopted
                fields.insert(0, f"[{support}](../research/{source})" if support else "—")
            lines.append("| `" + key + "` | " + " | ".join(fields) + " |")
        lines.append("")
    notes = []
    for (area, key, op), cell in sorted(cells.items()):
        if area == scope:
            for level, (target, note) in cell.items():
                if note:
                    notes.append(f"- [`{key}` · {OPERATIONS[op]} · {level}](../research/{target}) — {note}")
    if notes:
        lines += ["### Условия отдельных проверок", "", *notes, ""]
    return lines


def counts(cells, scope, op):
    if op not in SCOPES[scope]:
        return "н/п"
    totals = Counter(level for (area, _, action), cell in cells.items()
                     if (area, action) == (scope, op) for level in cell if level != "н/п")
    return " · ".join(f"{level} {totals[level]}" for level in LEVELS if totals[level]) or "—"


def overview(cells, groups):
    rows = table(["Операция", "[CF](coverage/configuration.md)", "[CFE](coverage/extensions.md)",
                  "[Заимствованные](coverage/extensions.md#заимствованные-объекты-cfe)"])
    for op, title in OPERATIONS.items():
        rows.append("| " + title + " | " + " | ".join(counts(cells, s, op) for s in SCOPES) + " |")
    legend = [f"| **{level}** | {meaning} |" for level, meaning in LEVELS.items()]
    return ["# Матрица покрытия помещения CRS Tools", "", BANNER, "",
            "[CF](coverage/configuration.md) · [CFE](coverage/extensions.md) · "
            "[Механизмы](coverage/mechanisms.md) · [Ограничения](limitations.md) · "
            "[Исследования](research/README.md)", "",
            "Выберите компонент, класс и операцию. Нажмите на отметку, чтобы увидеть условия опыта. "
            "Для CFE проверьте принадлежность объекта и режим совместимости.", "",
            "Например, при переименовании [справочника](research/coverage-classes.md#catalog) "
            "проверены локальный пакет CRS и запрос Конфигуратора. Для "
            "[документа](research/coverage-classes.md#document) сервер принял пакет CRS.", "",
            "## Уровни подтверждения", "", *table(["Код", "Подтверждение"]), *legend,
            "| **—** | Для этой области нет отдельной оценки. Это не запрет платформы. |", "",
            "## Охват механизмов", "",
            "Числа показывают количество классов с указанным видом доказательства. "
            "Одна операция может иметь несколько отметок. Складывать их для расчёта готовности нельзя. "
            "Для встроенного элемента проверяется пакет владельца.", "", *rows, "",
            "[Проверка сокращённых списков в истории "
            "CF](research/workspace-storage.md#неполные-регистрации-в-истории-release) подтверждает чтение регистраций "
            "владельца и воспроизведение нативных состояний. [Перестановки при добавлении и удалении "
            "объектов](research/workspace-storage.md#порядок-регистраций-корня-в-release-333) проверяются при локальной "
            "проекции истории. [Добавление и удаление модуля у существующего "
            "владельца](research/workspace-storage.md#модули-существующих-объектов-в-release-334) проверены локально в "
            "обоих покрытиях CF, включая восстановление истории. [Список поддержки "
            "поставщика](research/workspace-storage.md#поддержка-поставщика-в-release-335) сверили по версиям при "
            "неизменном вложении. [Добавленные реквизиты документов](research/workspace-storage.md#реквизиты-документов-в-release-335) "
            "сверили по нативным записям и закреплённому XML. [Группа с кнопкой и команда формы обработки](research/workspace-storage.md#форма-обработки-в-release-338) "
            "проверены вместе с модулем на историческом потоке CF. В истории CF проверяются совместные переименования и добавления. Счётчики серверных операций остаются прежними.", "",
            "## Корень и верхний уровень", "",
            f"Корень и {len(groups[0][1]) - 1} классов его коллекций по "
            "[карте XML](../src/crs_tools/metadata/metadata_structure_221.json). "
            "[Таблица CF](coverage/configuration.md#корень-и-верхний-уровень) · "
            "[Таблица CFE](coverage/extensions.md#корень-и-верхний-уровень).", "",
            "## Дочерние и внешние классы", "",
            f"Ещё {len(groups[1][1])} классов. [CF](coverage/configuration.md#дочерние-и-внешние-классы) · "
            "[CFE](coverage/extensions.md#дочерние-и-внешние-классы). "
            "Уточняйте владельца. Отдельные внешние отчёты и обработки находятся вне дерева конфигурации.", "",
            "## Возможности платформы для CFE", "",
            "[Условия платформы и источники](research/coverage-classes.md#возможности-платформы-для-cfe). "
            "Возможность создания и возможность заимствования проверяются отдельно от готовности пакета.", "",
            "## Границы компилятора, платформы и CRS", "",
            "[Причины отказа](limitations.md) · [Форматы и контрольные примеры](research/coverage-formats.md) · "
            "[Формы и ограничения](research/coverage-forms.md).", "",
            "## Автоматические и явные изменения", "",
            "[Состав пакета и условия исключения связанных объектов](research/coverage-rules.md#автоматические-и-явные-изменения).", "",
            "## Как переносить результаты на новые сценарии", "",
            "[Правила и контрпримеры](research/coverage-rules.md#как-переносить-результаты-на-новые-сценарии). "
            "Сопоставьте UUID, владельца, регистрацию и потоки. Предположение отмечайте отдельно.", "",
            "## Маршруты от XML до помещения", "",
            "[Полная и частичная основа, адресные операции и серверные циклы]"
            "(research/coverage-routes.md#подтверждение-маршрутов). "
            "Например, для [общей формы CFE](research/coverage-observations.md#общая-форма-cfe) "
            "пакет из полной основы и адресный пакет проверены на разных этапах.", "",
            "## Следующие проверки CRS", "",
            "[Открытые проверки](research/coverage-routes.md#следующие-проверки-crs) · "
            "[состояние проекта](status.md#дальнейшее-развитие).", "",
            "## Обновление матрицы", "",
            "Проверьте источники [реестра](coverage/evidence.json), затем выполните "
            "`python tools/build_commit_coverage.py`. Для проверки без записи добавьте `--check`."]

def mechanisms(cells):
    lines = ["# Механизмы помещения", "", BANNER, "", NAV, "",
             "Ниже приведены примеры по операциям. Для каждого уровня дана ссылка на один "
             "проверенный сценарий или основание гипотезы. Полный состав смотрите по классам.", "",
             "[Правила для формы, связей, порядка и UUID](../research/coverage-rules.md#общие-механизмы-помещения) · "
             "[Проверки маршрутов](../research/coverage-routes.md#подтверждение-маршрутов)", "",
             "## Как выбрать механизм", "",
             "| Изменение | Что сверять |",
             "| --- | --- |",
             "| [Модуль BSL](../research/modules.md) | Ключ потока, сжатые данные и версии соседних модулей. |",
             "| [Форма](../research/coverage-forms.md) | Менялся ли макет, модуль или только путь владельца. |",
             "| [Ссылки](../research/coverage-dependencies.md) | UUID и владельца цели до и после изменения. |",
             "| [Коллекция](../research/coverage-rules.md#общие-механизмы-помещения) | Состав, позиции и необходимость передавать тело. |",
             "| [Заимствование](../research/coverage-adoption.md) | Принадлежность и применимость к целевой конфигурации. |", ""]
    for op, title in OPERATIONS.items():
        lines += ["## " + title, ""]
        for scope in SCOPES:
            if op not in SCOPES[scope]:
                continue
            examples = {}
            for (area, key, action), cell in sorted(cells.items()):
                if (area, action) == (scope, op):
                    for level, (target, _) in cell.items():
                        if level != "н/п":
                            examples.setdefault(level, f"[{key} · {level}](../research/{target})")
            items = [examples[level] for level in LEVELS if level in examples]
            lines.append(f"- **{TITLES[scope]}** — " + (", ".join(items) or "нет отдельного подтверждения"))
        lines.append("")
    return lines


def render():
    classes = json.loads(SCHEMA.read_text(encoding="utf-8-sig"))["classes"]
    root = ["Configuration"] + [item["xml_name"] for item in classes["Configuration"]["collections"]]
    if len(set(root)) != len(root) or not set(root) <= classes.keys():
        raise ValueError("Нарушен состав коллекций Configuration")
    groups = [("Корень и верхний уровень", root), ("Дочерние и внешние классы", sorted(classes.keys() - set(root)))]
    data = json.loads(REGISTRY.read_text(encoding="utf-8"))
    cells, rules = load_evidence(data, set(classes), DOCS / "research")
    intro = [BANNER, "", NAV, "",
             "Правка относится к телу объекта. Имя означает переименование с прежним UUID. "
             "Ресурс — внешний поток, включая BSL. Порядок проверяется при неизменном составе. "
             "Отметка относится только к примеру по ссылке.", ""]
    files = {
        "commit-coverage.md": overview(cells, groups),
        "coverage/configuration.md": ["# Покрытие CF", "", *intro, *class_tables("CF", groups, cells, rules)],
        "coverage/extensions.md": [
            "# Покрытие CFE", "", *intro,
            "[Собственные](#собственные-объекты-cfe) · [Заимствованные](#заимствованные-объекты-cfe)", "",
            "Столбец «Платформа» показывает документированные условия. Прочерк означает, что "
            "условие отдельно не классифицировано. Для корня указаны операции над самим расширением.", "",
            "¹ Для ботов и WebSocket-клиентов заявлена версия 8.5.5. Отказ для 8.5.1.1529 "
            "ограничен условиями опыта. [Подробности](../research/coverage-classes.md#возможности-платформы-для-cfe).", "",
            *class_tables("CFE", groups, cells, rules), *class_tables("adopted", groups, cells, rules)],
        "coverage/mechanisms.md": mechanisms(cells),
    }
    pages = {DOCS / name: "\n".join(lines).rstrip() + "\n" for name, lines in files.items()}
    guide = DOCS / "limitations.md"
    pages[guide] = limitation_page(guide.read_bytes().decode("utf-8"), cells)
    return pages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Только проверить актуальность")
    args = parser.parse_args()
    try:
        files = render()
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.error(str(error))
    changed = [p for p, s in files.items() if not p.exists() or p.read_text(encoding="utf-8") != s.replace("\r\n", "\n")]
    if args.check and changed:
        parser.error("Обновите матрицу и ограничения: " + ", ".join(p.name for p in changed))
    for path in changed:
        path.write_bytes(files[path].encode("utf-8"))


if __name__ == "__main__":
    main()
