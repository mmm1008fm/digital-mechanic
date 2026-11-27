# Стенд

Как за 5 минут поднять «Цифрового механика» из чистого клона, подключить заглушки НейроДВС и выставить стенд наружу. Порты в примерах: приложение 8829, Mock ML 8836, Mock ТОиР 8837.

## Что понадобится

- Клон репозитория.
- Для запуска без Docker: Python 3.12 и [uv](https://docs.astral.sh/uv/getting-started/installation/).
- Для запуска в контейнере: Docker с Compose 2.24 или новее.
- Для данных заказчика: каталог заглушек `neurodvs_hackathon_mock_2026-11-16` (в нём `mock_ml/`, `mock_toir/`, `data/vehicles.json`, `requirements.txt`) и, если есть, PDF руководств с `manifest.json`. Материалы выдаёт организатор, в Git и в образ они не попадают.

## Без Docker

Учебный режим без материалов заказчика поднимается одной командой:

```console
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8829
```

Режим НейроДВС. Укажите путь к каталогу заглушек и запустите их в фоне. Флаг `--no-project` нужен, чтобы `uv` не принял каталог заглушек за часть нашего проекта.

```console
MOCK=/путь/к/neurodvs_hackathon_mock_2026-11-16
(cd "$MOCK" && uv run --no-project --with-requirements requirements.txt uvicorn mock_ml.app:app --port 8836) &
(cd "$MOCK" && uv run --no-project --with-requirements requirements.txt uvicorn mock_toir.app:app --port 8837) &
cat > .env <<EOF
MOCK_ML_URL=http://127.0.0.1:8836
NEURODVS_VEHICLES_PATH=$MOCK/data/vehicles.json
MOCK_ML_TIMEOUT=5
MOCK_TOIR_URL=http://127.0.0.1:8837
EOF
uv run --locked --env-file .env uvicorn app.main:app --host 127.0.0.1 --port 8829
```

Базы лежат в `data/` клона. Остановка: `Ctrl+C` для приложения и `kill %1 %2` для заглушек.

## Через Docker Compose

```console
mkdir -p data manuals
cp -r /путь/к/neurodvs_hackathon_mock_2026-11-16 data/neurodvs_mock
cat > .env <<EOF
MOCK_ML_URL=http://mock-ml:8000
MOCK_TOIR_URL=http://mock-toir:8000
EOF
export APP_VERSION=$(git describe --tags --always --dirty)
docker compose --profile mocks up -d --build
```

Приложение откроется на `http://127.0.0.1:8829`. Без `--profile mocks` и без `MOCK_ML_URL` в `.env` стенд работает на учебных данных.

| Сервис | Что делает |
| --- | --- |
| `app` | Образ из `Dockerfile`: Python 3.12, зависимости строго по `uv.lock` без dev-группы, пользователь без прав root, версия сборки в `APP_VERSION` |
| `mock-ml`, `mock-toir` | Профиль `mocks`. Запускают заглушки заказчика из смонтированного каталога его же `requirements.txt`. Внутри сети compose отвечают на `http://mock-ml:8000` и `http://mock-toir:8000`, с машины — на `127.0.0.1:8836` и `127.0.0.1:8837` |

Тома и каталоги:

| Где на машине | В контейнере | Что лежит |
| --- | --- | --- |
| том `digital-mechanic_app-data` | `/app/data` | База снимков, база руководств, копии PDF после импорта |
| `NEURODVS_MOCK_DIR`, по умолчанию `./data/neurodvs_mock` | `/neurodvs` и `/mock`, только чтение | Каталог заглушек заказчика. Приложение читает `/neurodvs/data/vehicles.json` |
| `MANUALS_DIR`, по умолчанию `./manuals` | `/manuals`, только чтение | PDF руководств и `manifest.json` |

`data/` и `manuals/` в клоне перечислены в `.gitignore`, поэтому материалы заказчика не попадут в коммит. Пути баз и `NEURODVS_VEHICLES_PATH` для контейнера compose задаёт сам, значения из `.env` для них не действуют.

Журналы: `docker compose logs -f app`. Остановка: `docker compose --profile mocks down`, данные в томе сохраняются.

## Руководства заказчика

Положите PDF и `manifest.json` в `manuals/`. Поле `file` в манифесте указывает путь к PDF относительно манифеста. Импорт:

```console
# без Docker
uv run --locked --env-file .env python -m app.knowledge.cli import manuals/manifest.json
# в compose
docker compose exec app python -m app.knowledge.cli import /manuals/manifest.json
```

Повторный импорт того же файла ничего не меняет. Формат манифеста описан в [`app/knowledge/README.md`](../app/knowledge/README.md). Сервер импортирует манифест из `DIGITAL_MECHANIC_MANUALS` сам при старте. Для compose это `DIGITAL_MECHANIC_MANUALS=/manuals/manifest.json` в `.env`.

Разбор PDF идёт через `pypdf`, страницы, которые он не разобрал, читает `pdftotext` из пакета `poppler-utils`. В образе пакет уже есть, без Docker поставьте его сами: `sudo apt-get install poppler-utils`. Сканам без текстового слоя нужен OCR до импорта.

## Переменные окружения

Приложение читает переменные из окружения процесса. Без Docker их передаёт `uv run --env-file .env`, в compose — `env_file: .env`. Образец — `.env.example`.

| Переменная | По умолчанию | Что задаёт | Где читается |
| --- | --- | --- | --- |
| `MOCK_ML_URL` | нет | Адрес Mock ML. Без неё приложение работает на учебных данных | `app/main.py` |
| `NEURODVS_VEHICLES_PATH` | нет | Путь к `data/vehicles.json` заказчика. Обязательна вместе с `MOCK_ML_URL` | `app/diagnostics/neurodvs.py` |
| `MOCK_ML_TIMEOUT` | `5` | Таймаут `POST /diagnose`, секунды | `app/diagnostics/neurodvs.py` |
| `MOCK_TOIR_URL` | нет | Адрес Mock ТОиР. Без неё подтверждённая заявка остаётся в приложении | `app/workorders/toir.py`, `app/api/health.py` |
| `MOCK_TOIR_TIMEOUT` | `10` | Таймаут `POST /tickets`, секунды | `app/main.py` |
| `DIGITAL_MECHANIC_DB` | `data/digital-mechanic.sqlite3` | База снимков диагностики и заявок | `app/main.py` |
| `DIGITAL_MECHANIC_KNOWLEDGE_DB` | `knowledge.sqlite3` рядом с базой снимков | База руководств | `app/main.py`, `app/knowledge/cli.py` |
| `DIGITAL_MECHANIC_MANUALS` | учебный корпус | Манифест руководств для импорта при старте | `app/main.py` |
| `DIGITAL_MECHANIC_LLM_BASE_URL` | нет | Адрес API модели, совместимого с OpenAI. Пока не заданы адрес, ключ и модель, чат отвечает по руководствам без LLM | `app/agent/settings.py` |
| `DIGITAL_MECHANIC_LLM_API_KEY` | нет | Ключ API модели | `app/agent/settings.py` |
| `DIGITAL_MECHANIC_LLM_MODEL` | нет | Имя модели у провайдера | `app/agent/settings.py` |
| `DIGITAL_MECHANIC_LLM_TIMEOUT` | `30` | Предел на ответ агента, секунды | `app/agent/settings.py` |
| `APP_VERSION` | `dev` | Версия сборки. Образ получает её из аргумента сборки | `app/api/health.py` |
| `UVICORN_HOST`, `UVICORN_PORT` | `0.0.0.0`, `8000` в образе | Адрес и порт сервера в контейнере. Без Docker те же значения задают `--host` и `--port` | uvicorn |

Только для compose, в `.env` или в окружении оболочки:

| Переменная | По умолчанию | Что задаёт |
| --- | --- | --- |
| `APP_PORT` | `8829` | Порт приложения на машине |
| `APP_BIND` | `127.0.0.1` | Адрес публикации порта. `0.0.0.0` открывает приложение без прокси |
| `MOCK_ML_PORT`, `MOCK_TOIR_PORT` | `8836`, `8837` | Порты заглушек на `127.0.0.1` машины |
| `NEURODVS_MOCK_DIR` | `./data/neurodvs_mock` | Каталог заглушек заказчика |
| `MANUALS_DIR` | `./manuals` | Каталог PDF руководств и манифеста |

Ключи кладите только в `.env` на машине стенда. Файл исключён из Git.

## Проверка, что стенд жив

```console
curl -s http://127.0.0.1:8829/api/vehicles | python3 -m json.tool | head
curl -s http://127.0.0.1:8829/api/vehicles/M333YK47/sessions
curl -s http://127.0.0.1:8829/api/vehicles/M333YK47/sessions/S-0005
```

В режиме НейроДВС первый запрос возвращает 50 машин заказчика, в учебном — `demo-vehicle-01`. В результате проверки `diagnostic.status` повторяет статус НейроДВС, а `state` говорит экрану, что делать: `normal`, `anomaly` или `retry_recording` при сбое записи (`check_failed`). Ответ `503 ml_unavailable` значит, что Mock ML не отвечает по `MOCK_ML_URL`.

Одним запросом проверяется всё сразу, включая версию сборки:

```console
curl -s http://127.0.0.1:8829/api/health
```

`status: ok` или `degraded` с кодом 200 — стенд работает, в `checks` видно, какой внешний сервис отказал. Код 503 — недоступна база снимков. Разбор отказов — в [`docs/health.md`](health.md).

В контейнере `docker compose ps` показывает `healthy`, когда `/api/health` отвечает кодом 200.

## Выставить наружу через HTTPS

Оставьте `APP_BIND=127.0.0.1` и поставьте перед приложением [Caddy](https://caddyserver.com/docs/quick-starts/reverse-proxy). Он сам получит сертификат Let's Encrypt, если DNS-имя указывает на машину и открыты порты 80 и 443. `/etc/caddy/Caddyfile`:

```caddyfile
mechanic.example.ru {
	encode zstd gzip
	reverse_proxy 127.0.0.1:8829
}
```

```console
sudo systemctl reload caddy
curl -s https://mechanic.example.ru/api/vehicles | head -c 200
```

Без своего домена подойдёт имя вида `<ip-с-дефисами>.sslip.io`.

## Обновление и откат

Каждая сборка помечается версией: образ получает тег `digital-mechanic:$APP_VERSION`, а прежние образы остаются на машине.

```console
git pull --ff-only
export APP_VERSION=$(git describe --tags --always --dirty)
docker compose --profile mocks up -d --build
docker image ls digital-mechanic
```

Откат на собранную ранее версию без пересборки:

```console
APP_VERSION=<прежняя версия> docker compose --profile mocks up -d --no-build
```

Если прежнего образа нет, соберите его из коммита: `git checkout <коммит>`, затем команды обновления. Без Docker: `git checkout <коммит>` и перезапуск `uv run`.

База снимков переживает обновление. Если новая версия меняет схему базы руководств, база пересоздаётся при старте: повторите импорт руководств. Перед обновлением можно сохранить том:

```console
docker compose cp app:/app/data ./backup-$(date +%F)
```

## Проверки в CI

`.github/workflows/ci.yml` запускается на каждый PR и на push в `main`. Задача `tests` ставит uv, выполняет `uv sync --locked` и `uv run --locked python -m pytest -q -W error`. Задача `image` проверяет `compose.yaml`, собирает образ без публикации с `APP_VERSION` равной хешу коммита, проверяет, что процесс работает не от root, проверяет наличие `pdftotext`, запускает контейнер, ждёт `status: ok` от `/api/health` и запрашивает учебную машину и отклонение с заключением. Ключи и материалы заказчика CI не нужны. Отдельного линтера в проекте пока нет.
