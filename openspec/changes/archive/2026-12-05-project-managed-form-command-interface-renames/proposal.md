## Why

Старые пути в Form.xml мешают ibcmd-rs компилировать отдельную правку формы после переименования связанных объектов.

## What Changes

Автоматически обновлять проверенные ссылки в NavigationPanel и CommandBar. Независимые правки входят в пакет, а форма без правок переиспользует поток, если он выгружается в целевой XML.

## Capabilities

### Modified Capabilities

- `complete-xml-change-planning`
- `partial-xml-change-planning`
- `python-local-preparation`
