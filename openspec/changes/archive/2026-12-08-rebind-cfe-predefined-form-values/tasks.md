## 1. CFE predefined form values

- [x] 1.1 Reproduce the reverse export failure and prove that the typed recovery route can compile the form.
- [x] 1.2 Supply verified predefined value redirects to the existing recovery and packet checks.
- [x] 1.3 Verify the package, unchanged module, deletion guard and independent CFE export.

## Результаты

До исправления изменение UUID при прежнем имени приводило к расхождению
обратной выгрузки Form.xml. Теперь пакет обновляет поток предопределённых
данных и поток формы. Проверено, что меняется только UUID типизированной
ссылки. Тело, макет XML и встроенный модуль сохраняются. Отдельно
проверена совместная правка общего модуля.

Конфигуратор 8.5.1.1529 загрузил подготовленный CFE во временную базу.
Обратная выгрузка Form.xml, встроенного модуля и Predefined.xml
совпала с целевыми файлами. Тесты подтвердили отказ при удалении
используемого значения и сохранение прежнего механизма для перечислений.

На том же образце ibcmd-rs отклоняет отдельную правку корневого Version
на обратной выгрузке Configuration.xml даже при исходных предопределённых
данных.
