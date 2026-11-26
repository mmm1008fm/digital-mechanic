# План работ по «Цифровому механику»

В GitHub видны актуальная очередь задач, подзадачи и ход каждого этапа. Десять исходных карточек MVP служат рабочими пакетами. При оценке используйте либо пакет, либо его подзадачи. [Все этапы](https://github.com/mmm1008fm/digital-mechanic/milestones)

## Что брать первым

- **Матвей, `potamotus`**. Локальный API [#15](https://github.com/mmm1008fm/digital-mechanic/issues/15) → снимки результата [#16](https://github.com/mmm1008fm/digital-mechanic/issues/16) → состояния диагностики [#17](https://github.com/mmm1008fm/digital-mechanic/issues/17). Из учебного снимка затем собираются заключение и заявка. Матвей ведёт сервер, НейроДВС, ТОиР и техническую поставку.
- **Тимофей, `timsonyk`**. Учебный PDF [#18](https://github.com/mmm1008fm/digital-mechanic/issues/18) → импорт [#19](https://github.com/mmm1008fm/digital-mechanic/issues/19) → поиск [#20](https://github.com/mmm1008fm/digital-mechanic/issues/20). Страницу выбора машины [#27](https://github.com/mmm1008fm/digital-mechanic/issues/27) можно начать параллельно на контрактных ответах. Тимофей ведёт библиотеку, интерфейс и проверку поиска с механиками.
- **Владелец проекта, `mmm1008fm`**. Реестр применимости [#13](https://github.com/mmm1008fm/digital-mechanic/issues/13) и примеры входа и выхода [#14](https://github.com/mmm1008fm/digital-mechanic/issues/14). Внешние зависимости фиксируются по мере подтверждения. Учебная сборка может стартовать параллельно.

Локальный API, снимки и состояния качества переданы на ревью. [PR #81](https://github.com/mmm1008fm/digital-mechanic/pull/81)

## Этапы и результаты

| Этап | Что принимаем |
| --- | --- |
| [Первая сквозная версия](https://github.com/mmm1008fm/digital-mechanic/milestone/1) | Учебный сигнал → применимая страница → подтверждённый JSON. Пройдены ошибки записи, подмена сессии и повтор подтверждения. [#34](https://github.com/mmm1008fm/digital-mechanic/issues/34) |
| [Тестовые интеграции](https://github.com/mmm1008fm/digital-mechanic/milestone/2) | НейроДВС и ТОиР проверены на разрешённых стендах. Источники, доступ и лицензии PDF проверены отдельно. [#47](https://github.com/mmm1008fm/digital-mechanic/issues/47) · [#76](https://github.com/mmm1008fm/digital-mechanic/issues/76) · [#77](https://github.com/mmm1008fm/digital-mechanic/issues/77) |
| [Полевой пилот](https://github.com/mmm1008fm/digital-mechanic/milestone/3) | Поиск, время механика и исходы смены измерены отдельно. НейроДВС оценивается на независимой выборке. На 5× ссылаемся только по фактическому журналу. [#49](https://github.com/mmm1008fm/digital-mechanic/issues/49) · [#55](https://github.com/mmm1008fm/digital-mechanic/issues/55) · [#78](https://github.com/mmm1008fm/digital-mechanic/issues/78) |
| [Выпуск и поддержка](https://github.com/mmm1008fm/digital-mechanic/milestone/4) | Сборку можно повторить. Обновление, откат и применение сроков хранения проверены на стенде. У пилота есть критерий остановки и решение о следующей фазе. [#60](https://github.com/mmm1008fm/digital-mechanic/issues/60) · [#79](https://github.com/mmm1008fm/digital-mechanic/issues/79) · [#80](https://github.com/mmm1008fm/digital-mechanic/issues/80) · [#67](https://github.com/mmm1008fm/digital-mechanic/issues/67) |
| [Модели и новые парки](https://github.com/mmm1008fm/digital-mechanic/milestone/5) | Для подключаемых модификаций есть утверждённые источники, отдельная оценка и тест разделения парков. [#72](https://github.com/mmm1008fm/digital-mechanic/issues/72) · [#74](https://github.com/mmm1008fm/digital-mechanic/issues/74) · [#75](https://github.com/mmm1008fm/digital-mechanic/issues/75) |

Порядок связан с доступностью материалов. MVP собирается на синтетических примерах. Тестовые интеграции требуют разрешённых образцов и доступов. Реальный пилот начинается после согласования корпуса и участников. Подключение остальных моделей зависит от решения о расширении и от применимых документов.

## Как выбирать и сдавать задачу

- У задачи один ответственный. Перед стартом открой связанные задачи и проверь, какие результаты уже готовы. Для зависимых доработок можно начать с оговорённых фикстур, если это указано в карточке.
- Создавай отдельную ветку по номеру Issue. В PR приложи проверяемый результат, команды или шаги проверки и известные ограничения. При изменении контракта сверь обе стороны со смежным владельцем.
- Закрывай задачу по её критерию приёмки. Рабочий пакет закрывается после принятых подзадач и общей проверки. Условный эксперимент по гибридному поиску можно закрыть обоснованным решением без запуска.
- Текущие назначения смотри в GitHub Issues. [Матвей](https://github.com/mmm1008fm/digital-mechanic/issues?q=is%3Aissue%20assignee%3Apotamotus) · [Тимофей](https://github.com/mmm1008fm/digital-mechanic/issues?q=is%3Aissue%20assignee%3Atimsonyk) · [Владелец проекта](https://github.com/mmm1008fm/digital-mechanic/issues?q=is%3Aissue%20assignee%3Ammm1008fm)

[Интерфейсы MVP](mvp.md) · [База руководств](knowledge-base.md) · [Протокол замера](benchmark/README.md)
