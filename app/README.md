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

## Вопросы механика

```console
curl -s -X POST http://127.0.0.1:8000/api/vehicles/demo-vehicle-01/sessions/demo-session-002/questions \
  -H 'Content-Type: application/json' \
  -d '{"result_id": "demo-result-002", "question": "Какой зазор впускного клапана?"}'
```

Ответ имеет тот же вид, что `assessment`: `{result_id, disposition, message, claims, citations}`. Вопрос относится к текущему снимку сессии. Вопросы принимаются в состояниях `normal` и `anomaly`.

| Ситуация | Результат |
| --- | --- |
| Найденные фрагменты подтверждённой редакции покрывают все значимые слова вопроса | `answer`. Утверждение несёт текст фрагмента дословно. Строка таблицы и фрагмент с единицей измерения идут как `kind=norm` со значением, единицей и условием |
| Для модели допустимы две редакции одного руководства | `clarify` |
| В вопросе названа другая модель из базы или неподтверждённая редакция | `clarify` |
| Фрагментов нет или они не покрывают вопрос, модель из вопроса без руководств | `abstain`. Сообщение предлагает посмотреть материалы или передать вопрос мотористу на дефектовку |
| `result_id` старого или чужого снимка | `409 stale_result` |
| Состояние `retry_recording` или `review_recording` | `409 request_not_allowed` |
| Неверное тело запроса | `422 invalid_input` |

При `clarify` и `abstain` `claims` и `citations` пусты. Детерминированный ответ осторожен: если в вопросе есть слово, которого нет в найденных фрагментах, например «шатунных», сервер откажет, а не ответит про болты головки. Сборка ответа из фрагментов общая с заключением, LLM-композитор подключится через тот же шов.

## Данные НейроДВС

Адаптер `app/diagnostics/neurodvs.py` берёт машины и сессии из `vehicles.json` заказчика, а результат проверки получает запросом `POST {MOCK_ML_URL}/diagnose`. Материалы заказчика в Git не кладутся. Переменные окружения:

| Переменная | Значение |
| --- | --- |
| `MOCK_ML_URL` | Адрес Mock ML, например `http://127.0.0.1:8001`. Без неё запускается учебный адаптер |
| `NEURODVS_VEHICLES_PATH` | Путь к `data/vehicles.json` из материалов заглушки. Обязателен вместе с `MOCK_ML_URL` |
| `MOCK_ML_TIMEOUT` | Таймаут запроса в секундах, по умолчанию 5 |

Запустите заглушку в её каталоге командой `uvicorn mock_ml.app:app --port 8001`. Затем скопируйте `.env.example` в `.env`, укажите путь к `vehicles.json` и из корня репозитория выполните:

```console
uv run --locked --env-file .env uvicorn app.main:app
```

Ответ заглушки приводится к внутреннему результату диагностики:

| Поле НейроДВС | Внутреннее поле |
| --- | --- |
| `status` | `status` без изменений |
| `anomaly_type` (`F01`…`F14`) | `anomaly_code` |
| `anomaly_title` | `anomaly_title` |
| `anomaly_score`, `confidence`, `model_version` | без изменений |
| `description` при отклонении | `observations` |
| `description` при `check_failed` | `failure_reason` |
| `signal_quality`: `good`, `warning`, `bad` | `audio_quality`: `pass`, `pass` с `NEURODVS_SIGNAL_WARNING`, `fail` с `NEURODVS_SIGNAL_BAD` |
| `check_failed` | `failure_code=NEURODVS_CHECK_FAILED`, запись непригодна |

Описание от модели остаётся недоверенным текстом и в `message` не попадает. При `warning` к `message` добавляется предупреждение о записи с помехами.

Модель двигателя и время проверки `checked_at` берутся из `vehicles.json`. Список машин отдаёт поля карточки `garage_no`, `make`, `model`, `vehicle_type`, `fuel`; госномер — это `vehicle_id`. Список сессий отдаёт `checked_at`. У учебного адаптера эти поля равны `null`. `result_id` строится из машины, сессии и хеша от ответа, времени проверки, модели двигателя и версии сопоставления `MAPPING_VERSION`: изменившийся ответ даёт новый снимок, а после смены сопоставления старые снимки в базе не мешают новым. Ответ `404` или пара машина–сессия не из `vehicles.json` дают `not_found`. Сеть, таймаут и ответ `5xx` дают `ml_unavailable`. Ответ не по контракту даёт `invalid_ml_result`.

Прогон тестов:

```console
uv run --locked python -m pytest
```

Сквозная проверка API с чистой базы: отклонение, заключение, вопрос, цитата с физической страницей, предпросмотр, подтверждение и запреты заявки через HTTP.

```console
uv run --locked python -m pytest -q -W error tests/test_e2e_api.py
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
