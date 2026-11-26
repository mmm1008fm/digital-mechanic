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

Маршрут результата возвращает `diagnostic`, `state`, `message`, `assessment` и `can_preview`.

## Заключение по отклонению

Для `state=anomaly` поле `assessment` содержит ответ `{result_id, disposition, message, claims, citations}`. В остальных состояниях оно равно `null`. Наблюдение ML идёт отдельным утверждением `kind=observation` без ссылок. Причины, проверки, риски и нормативы (`cause`, `check`, `risk`, `repair`, `norm`) выходят только с цитатой фрагмента подтверждённой редакции руководства для точной модели двигателя. Текст такого утверждения совпадает с фрагментом дословно, поэтому число норматива приходит вместе с единицей и условием.

Заключение собирается без LLM по карточке кода отклонения в [`diagnostics/cards.json`](diagnostics/cards.json). Карточка задаёт сообщение и список утверждений: тип, поисковый запрос и обязательные подстроки фрагмента. Новый код ML, например `F01`, добавляется новой карточкой без правки кода. Сейчас есть только учебная карточка `DEMO_UNCLASSIFIED_SOUND`. Сборка ответа из найденных фрагментов вынесена в [`diagnostics/answers.py`](diagnostics/answers.py). Будущий LLM-композитор заменит функцию `compose_verbatim`.

| Ситуация | `disposition` | `claims` |
| --- | --- | --- |
| Карточка есть, фрагменты найдены | `answer` | Наблюдение и утверждения со ссылками |
| Для модели допустимы две редакции одного руководства | `clarify` | Пусто, `message` называет редакции |
| Нет карточки, нет руководства модели, фрагменты не найдены, база недоступна | `abstain` | Пусто, `message` предлагает ручную оценку |

База руководств по умолчанию лежит в `data/knowledge.sqlite3`, путь меняет `DIGITAL_MECHANIC_KNOWLEDGE_DB`. С учебным адаптером сервер при первом запуске сам импортирует учебный корпус из `knowledge/demo/manifest.json`, если в базе нет документов учебной модели. Для руководств заказчика импортируйте свой манифест заранее командой из [`knowledge/README.md`](knowledge/README.md).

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

## Подтверждение заявки

Заявка создаётся только по явному подтверждению механика и только из сохранённой ревизии предпросмотра.

```http
POST /api/vehicles/demo-vehicle-01/sessions/demo-session-002/defect-requests
{"result_id": "demo-result-002", "preview_revision": 1}
```

Ответ — `{request_id, delivery_status: "local", payload}`, где `payload` соответствует схеме подтверждённой заявки `1.0-draft`. Новая заявка возвращается с `201`, повтор того же подтверждения — с `200`. `GET /api/defect-requests/{request_id}` отдаёт то же тело, неизвестная заявка даёт `404 not_found`.

- Номер заявки, `confirmation.actor_id` и `confirmation.confirmed_at` ставит сервер. Пока авторизации нет, действует учебный контекст `fleet_id=demo-fleet`, `actor_id=demo-mechanic-01` из `app/workorders/context.py`.
- Заявки хранятся в таблице `defect_requests` с ограничением `UNIQUE(fleet_id, result_id)` и не изменяются. Сервер в одной транзакции сначала ищет готовую заявку. Повтор той же ревизии возвращает исходные номер и `payload`, в том числе после перезапуска. Другая ревизия даёт `409 already_confirmed`.
- Если заявки ещё нет, старый `result_id` даёт `409 stale_result`, неизвестная или не последняя ревизия — `409 stale_preview`. Норма, сбой проверки и запись плохого или неизвестного качества дают `409 request_not_allowed`.
- После подтверждения правка предпросмотра даёт `409 already_confirmed`.
