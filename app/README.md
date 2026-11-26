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
| `anomaly_score`, `confidence`, `model_version` | без изменений |
| `description` при отклонении | `observations` |
| `signal_quality`: `good`, `warning`, `bad` | `audio_quality`: `pass`, `pass` с `NEURODVS_SIGNAL_WARNING`, `fail` с `NEURODVS_SIGNAL_BAD` |
| `check_failed` | `failure_code=NEURODVS_CHECK_FAILED`, запись непригодна |

Модель двигателя берётся из карточки машины. `result_id` строится из машины, сессии и хеша ответа: изменившийся ответ даёт новый снимок. Ответ `404` или пара машина–сессия не из `vehicles.json` дают `not_found`. Сеть, таймаут и ответ `5xx` дают `ml_unavailable`. Ответ не по контракту даёт `invalid_ml_result`.

Прогон тестов:

```console
uv run --locked python -m pytest
```
