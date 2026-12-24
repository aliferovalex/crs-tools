# Механизмы помещения

<!-- Генератор: python tools/build_commit_coverage.py. Источник: docs/coverage/evidence.json -->

[Обзор и обозначения](../commit-coverage.md) · [CF](configuration.md) · [CFE](extensions.md) · [Механизмы](mechanisms.md) · [Реестр](evidence.json)

Ниже приведены примеры по операциям. Для каждого уровня дана ссылка на один проверенный сценарий или основание гипотезы. Полный состав смотрите по классам.

[Правила для формы, связей, порядка и UUID](../research/coverage-rules.md#общие-механизмы-помещения) · [Проверки маршрутов](../research/coverage-routes.md#подтверждение-маршрутов)

## Как выбрать механизм

| Изменение | Что сверять |
| --- | --- |
| [Модуль BSL](../research/modules.md) | Ключ потока, сжатые данные и версии соседних модулей. |
| [Форма](../research/coverage-forms.md) | Менялся ли макет, модуль или только путь владельца. |
| [Ссылки](../research/coverage-dependencies.md) | UUID и владельца цели до и после изменения. |
| [Коллекция](../research/coverage-rules.md#общие-механизмы-помещения) | Состав, позиции и необходимость передавать тело. |
| [Заимствование](../research/coverage-adoption.md) | Принадлежность и применимость к целевой конфигурации. |

## Создание

- **Основная конфигурация** — [Attribute · С](../research/coverage-classes.md#attribute), [AccountingFlag · П](../research/coverage-classes.md#accountingflag)
- **Собственные объекты CFE** — [AccountingRegister · П](../research/coverage-observations.md#владельцы-и-формы-cfe), [Bot · О](../research/coverage-classes.md#возможности-платформы-для-cfe)

## Правка

- **Основная конфигурация** — [Attribute · С](../research/coverage-classes.md#attribute), [AccountingRegister · П](../research/coverage-classes.md#accountingregister), [CommonForm · Н](../research/workspace-storage.md#независимая-сверка-нативных-свойств-с-конфигуратором)
- **Собственные объекты CFE** — [Attribute · П](../research/coverage-observations.md#настройки-и-типы-cfe)
- **Заимствованные объекты CFE** — [AddressingAttribute · П](../research/coverage-adoption.md#case-047)

## Имя

- **Основная конфигурация** — [Attribute · С](../research/coverage-classes.md#attribute), [Attribute · П](../research/coverage-relations.md#case-084), [Catalog · К](../research/coverage-classes.md#catalog)
- **Собственные объекты CFE** — [CalculationRegister · П](../research/coverage-classes.md#recalculation)
- **Заимствованные объекты CFE** — [Report · П](../research/coverage-relations.md#case-109), [Report · О](../research/coverage-relations.md#case-109)

## Удаление

- **Основная конфигурация** — [Attribute · С](../research/coverage-classes.md#attribute), [Bot · П](../research/coverage-classes.md#bot)
- **Собственные объекты CFE** — [AccountingRegister · П](../research/coverage-observations.md#владельцы-и-формы-cfe)

## Ресурс

- **Основная конфигурация** — [Catalog · С](../research/coverage-classes.md#catalog), [AccumulationRegister · П](../research/coverage-classes.md#accumulationregister), [ChartOfAccounts · Н](../research/coverage-classes.md#chartofaccounts), [CommonForm · О](../research/workspace-storage.md#прямая-компиляция-xml-в-записи-config)
- **Собственные объекты CFE** — [CommonForm · С](../research/coverage-observations.md#общая-форма-cfe), [BusinessProcess · П](../research/coverage-formats.md#case-021)
- **Заимствованные объекты CFE** — [AccountingRegister · П](../research/coverage-adoption.md#case-054)

## Замена UUID

- **Основная конфигурация** — [AccountingFlag · П](../research/coverage-classes.md#accountingflag)
- **Собственные объекты CFE** — [CommonModule · П](../research/coverage-forms.md#case-192)

## Порядок

- **Основная конфигурация** — [Catalog · П](../research/coverage-rules.md#общая-сборка-и-регистрация), [EnumValue · Г](../research/coverage-rules.md#как-переносить-результаты-на-новые-сценарии)
- **Собственные объекты CFE** — [Language · С](../research/coverage-observations.md#языки-и-нумераторы-cfe), [CommonForm · П](../research/coverage-observations.md#подсистемы-cfe), [Language · К](../research/coverage-rules.md#как-переносить-результаты-на-новые-сценарии)

## Заимствование

- **Заимствованные объекты CFE** — [AccountingRegister · П](../research/coverage-adoption.md#case-055), [ChartOfCharacteristicTypes · О](../research/coverage-adoption.md#case-065)

## Снятие

- **Заимствованные объекты CFE** — [CommonForm · П](../research/coverage-forms.md#case-200)

## Свои дети

- **Заимствованные объекты CFE** — [AccountingRegister · П](../research/coverage-adoption.md#case-059), [CalculationRegister · О](../research/coverage-relations.md#case-110)
