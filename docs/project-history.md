# История «Цифрового механика»

Контрольная точка 26 ноября 2026 года, 10:52 UTC. Время событий в журнале указано в UTC.

## Откуда продолжать

- **На `main`** к этой точке были инициализация и правила работы. Исследование в [PR #2](https://github.com/mmm1008fm/digital-mechanic/pull/2) и первая реализация в [PR #81](https://github.com/mmm1008fm/digital-mechanic/pull/81) оставались на ревью. Состояние `origin/main` проверяется после актуального `git fetch`.
- **Порядок реализации** — [#81, API](https://github.com/mmm1008fm/digital-mechanic/pull/81) → [#82, учебные PDF](https://github.com/mmm1008fm/digital-mechanic/pull/82) → [#84, импорт](https://github.com/mmm1008fm/digital-mechanic/pull/84) → [#85, поиск B0](https://github.com/mmm1008fm/digital-mechanic/pull/85) → [#86, доказательства](https://github.com/mmm1008fm/digital-mechanic/pull/86). От последней ветки идут [#90, открытие PDF](https://github.com/mmm1008fm/digital-mechanic/pull/90) и [#88, учебный эталон](https://github.com/mmm1008fm/digital-mechanic/pull/88) → [#89, рубрика](https://github.com/mmm1008fm/digital-mechanic/pull/89). При интеграции сверить базу и набор коммитов каждого PR.
- **Следующие задачи по коду** — заключение [#23](https://github.com/mmm1008fm/digital-mechanic/issues/23) после состояний [#17](https://github.com/mmm1008fm/digital-mechanic/issues/17) и доказательств [#21](https://github.com/mmm1008fm/digital-mechanic/issues/21). Предпросмотр [#25](https://github.com/mmm1008fm/digital-mechanic/issues/25) зависит от состояний. Страницу выбора [#27](https://github.com/mmm1008fm/digital-mechanic/issues/27) можно собирать параллельно на контрактных ответах.
- **Входные данные** — [#13](https://github.com/mmm1008fm/digital-mechanic/issues/13) и [#14](https://github.com/mmm1008fm/digital-mechanic/issues/14) фиксируют модификации, редакции и примеры заказчика. Подтверждение полевого эффекта и реальные интеграции остаются отдельными этапами. [Задачи и этапы](https://github.com/mmm1008fm/digital-mechanic/milestones)

## Хронология

| Когда, UTC | Что сделано и зачем | Результат и доказательство |
| --- | --- | --- |
| 26.11 · 07:42–07:44 | Инициализировали приватный репозиторий и закрепили распределение правок, отдельные ветки и ревью. | Начальные коммиты присутствуют в `main`. [Инициализация](https://github.com/mmm1008fm/digital-mechanic/commit/021e58c7e58bdc0d406c15c53236fb89387699ca) · [Правила](https://github.com/mmm1008fm/digital-mechanic/commit/a289b8422dec3a833eaaa72ab78f82c1181560b9) |
| 26.11 · 08:22–08:34 | Собрали аналоги, архитектуру и продуктовые гипотезы. Затем определили, как измерять цель 5× без потери качества. | Исследование и калькулятор лежат в открытом PR. 10 → 2 минуты — контрольный расчёт на синтетике. [PR #2](https://github.com/mmm1008fm/digital-mechanic/pull/2) · [Протокол](https://github.com/mmm1008fm/digital-mechanic/blob/a3151bcf27782ac676a47ee5806086a5c64ec57f/docs/research/benchmark/README.md) |
| 26.11 · 09:17–09:20 | Зафиксировали архитектуру для реализации: один сервер, учебная модель, HTTP-контракт, точные ссылки на PDF и явное подтверждение заявки. Завели первые десять рабочих пакетов. | Рабочие интерфейсы зафиксированы в ветке. MVP опирается на синтетические данные, пока заказчик подтверждает свои материалы. [Контракт](https://github.com/mmm1008fm/digital-mechanic/blob/7e111317ebb9d9562ba0138fd9e998a4aa360a94/docs/research/mvp.md) · [Пакеты MVP](https://github.com/mmm1008fm/digital-mechanic/milestone/1) |
| 26.11 · 09:26–09:33 | Развернули пакеты в 63 задачи по пяти этапам, добавили ответственных, приёмку и связи. | GitHub — источник актуальной очереди. Снимок порядка работ вынесен в документацию. [Этапы](https://github.com/mmm1008fm/digital-mechanic/milestones) · [Первый план](https://github.com/mmm1008fm/digital-mechanic/blob/b9408fb34f44a2fcc8e285b82b9287296ea60212/docs/research/delivery-plan.md) |
| 26.11 · 10:18–10:19 | При повторной ревизии добавили пять пробелов по PDF/OCR, входу, отдельной оценке НейроДВС, откату и срокам хранения. | Тимофей ведёт [#76](https://github.com/mmm1008fm/digital-mechanic/issues/76), [#77](https://github.com/mmm1008fm/digital-mechanic/issues/77), [#78](https://github.com/mmm1008fm/digital-mechanic/issues/78). Матвей ведёт [#79](https://github.com/mmm1008fm/digital-mechanic/issues/79) и [#80](https://github.com/mmm1008fm/digital-mechanic/issues/80). |
| 26.11 · 10:23–10:27 | Собрали локальный FastAPI, SQLite-снимки и обработку качества записи по задачам #15–17. | Прошли 16 тестов и HTTP-проверка из чистого клона. Учебный адаптер. Код передан на ревью. [PR #81](https://github.com/mmm1008fm/digital-mechanic/pull/81) |
| 26.11 · 10:40–10:41 | Тимофей добавил три учебных PDF, реестр файлов и контрольные случаи для похожей модели и спорной редакции. | По описанию PR, повторная генерация дала те же файлы. PR создан поверх серверной ветки. [PR #82](https://github.com/mmm1008fm/digital-mechanic/pull/82) · [Задача #18](https://github.com/mmm1008fm/digital-mechanic/issues/18) |
| 26.11 · 10:43 | Тимофей добавил SQLite-реестр редакций, извлечение абзацев, таблиц и печатных меток, а также CLI импорта. | В PR зафиксированы 28 прошедших тестов. Реальные руководства и сканы остаются для отдельной проверки. База — ветка учебных PDF. [PR #84](https://github.com/mmm1008fm/digital-mechanic/pull/84) · [Задача #19](https://github.com/mmm1008fm/digital-mechanic/issues/19) |
| 26.11 · 10:46–10:48 | Поиск по модификации и стабильные идентификаторы доказательств вынесли в последовательные PR. Отдельно предложили правила связи команды через GitHub. | Базы поиска и доказательств сверены с GitHub. Правила связи открыты на ревью в отдельном PR к `main`. [Поиск #85](https://github.com/mmm1008fm/digital-mechanic/pull/85) · [Доказательства #86](https://github.com/mmm1008fm/digital-mechanic/pull/86) · [Координация #87](https://github.com/mmm1008fm/digital-mechanic/pull/87) |
| 26.11 · 10:50–10:52 | На ветке доказательств подготовили учебный эталон вопросов и маршрут открытия PDF. Поверх учебного эталона добавили слепую форму оценки. | Эти три PR оставались открыты. Учебный эталон фиксирует процедуру проверки, а полевой замер остаётся впереди. [Эталон #88](https://github.com/mmm1008fm/digital-mechanic/pull/88) · [Рубрика #89](https://github.com/mmm1008fm/digital-mechanic/pull/89) · [Открытие PDF #90](https://github.com/mmm1008fm/digital-mechanic/pull/90) |

## Как сверять и пополнять

Конфигурация [`backlog_archivist`](../.codex/agents/backlog-archivist.toml) использует Luna с низким уровнем рассуждения. Из доверенного проекта можно дать Codex поручение «Подключи `backlog_archivist`. Сверь историю с GitHub, покажи порядок продолжения и предложи задачи там, где есть пробелы». Для изменения журнала или создания задач укажи это в поручении. [Настройка проектных агентов Codex](https://learn.chatgpt.com/docs/agent-configuration/subagents#custom-agents)

Первые две команды собирают данные без модели. Третья готовит короткое резюме через Codex.

```console
python scripts/project_context.py
python scripts/project_context.py --since 2026-11-26T10:43:00Z --issue 23 --issue 25
python scripts/project_context.py --review --limit 5 --issue 23 --issue 25
```

Скрипт требует Python 3.11+, Git и авторизованный GitHub CLI. Он возвращает компактный JSON с недавними событиями, текущими PR, назначениями и выбранными блокерами. `--since` сужает недавнюю активность, открытые PR продолжают отображаться. Отметка `queried_at_utc` соответствует началу сверки. При недоступности GitHub причина отмечена в `warnings`.

`--review` передаёт компактную сводку и последние записи авторизованному Codex CLI и возвращает короткий ответ в режиме чтения. Этот режим работает без изменения доверия к проекту. Luna проверена с CLI 0.172.0. Для другого установленного экземпляра Codex передай путь через `--codex-exe`.

В новую строку журнала внеси UTC, действие, основание, текущий статус и ссылку. При смене статуса добавляй событие отдельно. В точке продолжения оставляй ближайшие проверяемые задачи и их зависимости. Для записи о проверке указывай, кто её сообщил или каким фактическим прогоном она подтверждена.
