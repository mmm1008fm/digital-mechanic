# Учебный API «Цифрового механика»

Нужны Python 3.12 или новее и `uv`. Из корня чистого клона выполните:

```console
uv run --locked uvicorn app.main:app
```

Документация API доступна на `http://127.0.0.1:8000/docs`. Данные — синтетические. Вызовы внешних сервисов для запуска не нужны.

| Запрос | Результат |
| --- | --- |
| `GET /api/vehicles` | Учебная машина `demo-vehicle-01` с моделью `УЧ-ДВС-А` |
| `GET /api/vehicles/demo-vehicle-01/sessions` | Доступные учебные сессии |
| `GET /api/vehicles/demo-vehicle-01/sessions/demo-session-001` | Норма |
| `GET /api/vehicles/demo-vehicle-01/sessions/demo-session-002` | Отклонение и пригодная запись |
| `GET /api/vehicles/demo-vehicle-01/sessions/demo-session-003` | Сбой проверки |
| `GET /api/vehicles/demo-vehicle-01/sessions/demo-session-004` | Отклонение с непригодной записью |
| `GET /api/vehicles/demo-vehicle-01/sessions/demo-session-005` | Отклонение с неизвестным качеством |

Разные снимки диагностики остаются в локальной базе `data/digital-mechanic.sqlite3`. Через `DIGITAL_MECHANIC_DB` можно выбрать другой путь. В учебном адаптере последним считается новый ранее неизвестный `result_id`. Повтор известного ID не откатывает текущий результат. Порядок получения результатов реального ML-сервиса согласуется при подключении интеграции.

Маршрут результата возвращает `diagnostic`, `state`, `message`, `assessment` и `can_preview`. Сейчас `assessment` пуст. Подключение проверяемого заключения и ссылок ведётся в [задаче #23](https://github.com/mmm1008fm/digital-mechanic/issues/23).

Прогон тестов:

```console
uv run --locked python -m pytest
```

## Предпросмотр дефектовки

Для пригодного отклонения (`state=anomaly`) сервер готовит черновик заявки. Предпросмотр заявку не создаёт.

```http
PUT /api/vehicles/demo-vehicle-01/sessions/demo-session-002/defect-preview
{"result_id": "demo-result-002", "expected_preview_revision": null, "comment": "Стук на холостых", "priority": "routine"}
```

Ответ — `{result_id, preview_revision, draft: {summary, priority, checks}}`. Поля `comment` и `priority` можно опустить. Каждый запрос задаёт черновик целиком и сохраняет новую ревизию в таблице `defect_previews` той же базы.

- Первый предпросмотр создаётся с `expected_preview_revision=null`. При правке передаётся текущая ревизия, сервер возвращает следующую. Любое несовпадение даёт `409 stale_preview`.
- `checks` собираются из утверждений `kind=check` заключения вместе с полными цитатами. Проверки без источника в черновик не попадают.
- По умолчанию `priority=priority_review`. Без проверок с источником сервер ставит `manual_assessment` и `checks=[]`, другой приоритет даёт `422 invalid_input`.
- Замечание механика добавляется к `summary` и хранится в ревизии.
- Старый или чужой `result_id` даёт `409 stale_result`. Норма, сбой проверки и запись плохого или неизвестного качества дают `409 request_not_allowed`.
