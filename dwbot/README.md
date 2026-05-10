# dwbot

Telegram-бот для скачивания медиа из TikTok, Instagram, YouTube, RuTube, Pinterest, SoundCloud и Spotify. Работает на `aiogram 3` + `yt-dlp` + `Redis` и поддерживает несколько Telegram-токенов одновременно для распараллеливания загрузок.

## Возможности

- Поддержка TikTok, Instagram, YouTube, RuTube, Pinterest, SoundCloud и Spotify
- Очередь задач на Redis с воркерами в отдельных процессах
- Выбор формата загрузки (видео в разных качествах или MP3)
- До 4 параллельных Telegram-ботов (BOT_TOKEN, BOT_TOKEN_2..4)
- Локальный Telegram Bot API для отправки файлов до 2 ГБ
- Кэш метаданных, rate-limit на пользователя, отмена задач
- Команды администратора: список пользователей, добавление/удаление админов
- Понижение приоритета ffmpeg для VPS (nice/ionice)
- Авто-перезапуск упавших ботов и воркеров

## Требования

- Python 3.12+
- Redis 7+
- ffmpeg
- Опционально: Docker (для запуска локального Telegram Bot API) или собранный бинарь `telegram-bot-api`
- Опционально: cookies для YouTube/TikTok/Pinterest/SoundCloud (формат Netscape)

## Быстрый старт

```bash
git clone https://github.com/<your-username>/dwbot.git
cd dwbot

# 1. Установить зависимости
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. Создать .env из шаблона и заполнить токены
cp .env.example .env
$EDITOR .env

# 3. Запустить Redis (если не запущен)
#   macOS:  brew services start redis
#   Linux:  sudo systemctl start redis-server

# 4. Запустить бота и воркеров
python3 run.py
```

Альтернативный запуск через готовые скрипты:

```bash
scripts/setup.sh    # установит зависимости и создаст .env
scripts/start.sh    # запустит бота
scripts/stop.sh     # остановит бота
scripts/status.sh   # покажет состояние
```

## Локальный Telegram Bot API (файлы до 2 ГБ)

Публичный Bot API ограничивает отправку файлов 50 МБ. Чтобы отправлять до 2 ГБ, поднимите свой Bot API сервер:

1. Получите `TELEGRAM_API_ID` и `TELEGRAM_API_HASH` на https://my.telegram.org/apps и пропишите в `.env`.
2. Установите Docker (рекомендуется) или соберите бинарь `telegram-bot-api`.
3. Запустите:

```bash
scripts/start_bot_api.sh
```

`run.py` сам поднимет локальный сервер при старте, если в `.env` указан `BOT_API_SERVER=http://127.0.0.1:8081`.

## Запуск через Docker Compose

```bash
cp .env.example .env
$EDITOR .env
docker compose up -d --build
```

Поднимутся три сервиса: `redis`, `bot`, `worker`. Скачанные файлы окажутся в `./downloads`, cookies можно положить в `./cookies`.

## Cookies

Для приватного/возрастного контента yt-dlp нужны cookies в формате Netscape. Положите их в `data/cookies/`:

- `data/cookies/youtube_cookies.txt`
- `data/cookies/tiktok_cookies.txt`
- `data/cookies/pinterest_cookies.txt`
- `data/cookies/soundcloud_cookies.txt`

Cookies в репозиторий не коммитятся (см. `.gitignore`).

## Команды бота

Для пользователя:

- Просто отправить ссылку — бот предложит варианты загрузки
- `/stop` — отменить активные задачи

Для администратора (id указывается в `ADMIN_IDS`):

- `/users` — общее число пользователей
- `/admins` — список администраторов
- `/addadmin <user_id>` — назначить администратора
- `/removeadmin <user_id>` — снять администратора

## Структура проекта

```
app/
├── bot/            # aiogram-обработчики и админ-команды
├── worker/         # воркер очереди скачивания
├── downloader/     # обёртки над yt-dlp и платформенный код
├── queue/          # Redis-очередь задач
├── cache.py        # кэш метаданных
├── config.py       # настройки (pydantic-settings)
├── models.py       # модели задач/опций
├── rate_limit.py   # cooldown и лимит активных задач
└── url_parser.py   # парсинг поддерживаемых URL
data/
├── cookies/        # cookies для yt-dlp (gitignored)
├── downloads/      # временные файлы (gitignored)
├── redis/          # данные Redis (gitignored)
└── bot-api/        # данные локального Bot API (gitignored)
scripts/            # bash-скрипты для запуска/остановки
run.py              # основной запускатор
```

## Конфигурация

Все настройки задаются через `.env` (см. `.env.example`). Основные:

| Параметр | Значение | Описание |
|---|---|---|
| `BOT_TOKEN` | — | Токен бота от @BotFather (обязательно) |
| `BOT_TOKEN_2..4` | — | Доп. токены для распараллеливания |
| `BOT_API_SERVER` | пусто | URL локального Bot API |
| `REDIS_URL` | `redis://localhost:6379/0` | Адрес Redis |
| `NUM_WORKERS` | `2` | Количество воркеров |
| `MAX_FILE_SIZE_MB` | `2000` | Лимит размера файла |
| `MAX_ACTIVE_JOBS_PER_USER` | `1` | Сколько одновременных задач на пользователя |
| `MAX_QUEUE_SIZE` | `200` | Глобальный лимит очереди |
| `USER_COOLDOWN_SECONDS` | `3` | Антиспам между сообщениями |
| `ADMIN_IDS` | — | Telegram user id админов через запятую |

## Лицензия

MIT
