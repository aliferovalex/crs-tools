## ADDED Requirements

### Requirement: Транспорт не требует дополнительных библиотек OneScript

Пакет OneScript SHALL загружать клиент и передавать HTTP и TCP вызовы Python в стандартной установке OneScript без библиотеки `1connector`.

#### Scenario: Клиент загружается в стандартной установке OneScript

- **WHEN** пользователь загружает пакет CRS Tools через OneScript без установленного `1connector`
- **THEN** клиент создаётся, а публичные вызовы используют существующий транспорт Python
