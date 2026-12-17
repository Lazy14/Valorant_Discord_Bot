# Valorant Trio Ranked Analytics Bot

Модульний аналітичний Discord-бот на **Python 3.11+ (`discord.py`)** із хмарною базою даних **Supabase (PostgreSQL)** та інтеграцією **HenrikDev Unofficial Valorant API**. Створений спеціально для серйозного аналізу рейтингових (Competitive) ігор тріо у Valorant, контролю втоми (**Elo Protection**) та пре-матч підготовки.

---

## Основні можливості

- **Авто-трекер матчів тріо (`cogs/tracker.py`):**
  - Перевіряє нові Competitive-матчі щохвилини (**1 хвилина**) у фоні, а також підтримує ручну перевірку `/check`.
  - **Фільтр тріо:** фіксує матч виключно тоді, коли всі 3 зареєстровані гравці зіграли разом в одній команді.
  - Надсилає детальний пост-матч **Discord Embed**: карта, рахунок, розбивка **Attack vs Defense**, пістолетки, таблиця гравців (Агент, K/D/A, ACS, HS%, FB/FD, зміна RR) та поточний статус вечірньої сесії.
  - Сповіщає в каналі звітів, коли хтось із зареєстрованих гравців тріо запускає **Valorant** (з кулдауном 30 хв на гравця).
- **Аналітика синергії та мап-пулу (`cogs/analytics.py`):**
  - Загальний вінрейт тріо, найкращі та найгірші карти, середній вінрейт за Атаку / Захист, пістолетки.
  - Рейтинг найефективніших зв'язок із 3 агентів по кожній карті.
- **Менеджер сесій та Elo Protection (`cogs/session.py`):**
  - Автоматично об'єднує матчі з інтервалом менше **60 хвилин** в одну ігрову сесію.
  - **Детектор втоми (Elo Protection):** якщо у сесії 2+ поразки поспіль **і** середній ACS тріо впав більш ніж на 15% від базового, бот додає червоне попередження в пост-матч звіт із рекомендацією зробити перерву.
  - Історичний звіт по втомі: вінрейт та ACS для `1–2 гри`, `3–4 гри`, `5+ гри` в сесії.
- **Плейбук і пре-матч драфт (`cogs/strats.py`):**
  - Зберігання і швидкий перегляд дефолтних стратегій по картах (Attack / Defense).
  - Розумний `/draft`, що аналізує піки 2 рандомів, підбирає перевірені історичні зв'язки тріо з БД або пропонує збалансовану трійку ролей і мета-агентів для конкретної карти.
- **Готовність до 24/7 хмарного деплою:**
  - Вбудований легкий HTTP health-check сервер (`aiohttp.web`, `GET /` → `200 OK`) на порту `PORT` (за замовчуванням `8080`) та готовий `Dockerfile`.

---

## Структура проєкту

```text
.
├── bot.py                      # Точка входу, health-check сервер, завантаження Cogs
├── config.py                   # Завантаження та валідація .env
├── requirements.txt            # Залежності Python
├── .env.example                # Приклад змінних середовища
├── Dockerfile                  # Контейнер для деплою на Koyeb / Render
├── database/
│   ├── schema.sql              # SQL-скрипт створення таблиць у Supabase
│   └── db.py                   # Асинхронний клієнт-обгортка Supabase
├── services/
│   └── valorant_api.py         # Асинхронний клієнт HenrikDev API (v2/v3/v4, обробка 429)
├── utils/
│   ├── valorant_data.py        # Карти, ролі агентів, мета-піки та парсер драфту
│   └── analytics_helpers.py    # Логіка сесій, Elo Protection та форматування
└── cogs/
    ├── tracker.py              # /setup_player, /check + фоновий моніторинг матчів
    ├── analytics.py            # /trio_stats, /comps
    ├── session.py              # /session, /fatigue_report
    └── strats.py               # /strat_add, /strat, /draft
```

---

## Список слеш-команд

| Команда | Опис |
| :--- | :--- |
| `/setup_player [riot_name] [riot_tag] [discord_user]` | Реєструє гравця тріо, підтягує PUUID через API та зберігає в Supabase |
| `/check` | Примусово запускає перевірку останніх Competitive-матчів тріо прямо зараз |
| `/trio_stats [map]` | Загальна або покартова аналітика тріо (WR, найкращі/найгірші карти, Attack vs Defense) |
| `/comps [map]` | Топ найефективніших зв'язок із 3 агентів на обраній карті |
| `/session` | Статистика поточної або останньої сесії (W/L, RR, динаміка ACS, статус Elo Protection) |
| `/fatigue_report` | Вінрейт і середній ACS залежно від номера катки в сесії (1–2, 3–4, 5+) |
| `/strat_add [map] [side] [title] [description]` | Додає дефолтну стратегію або сетап у базу |
| `/strat [map]` | Показує всі збережені дефолти для карти (Attack / Defense) |
| `/draft [map] [random_roles]` | Підбирає найкращі зв'язки тріо під піки 2 рандомів (напр., `2 Duelists`) |

---

## Покрокове налаштування

### Крок 1. Створення безкоштовної БД у Supabase

1. Перейдіть на [supabase.com](https://supabase.com/) та увійдіть через GitHub.
2. Натисніть **New project**, оберіть організацію, задайте назву (наприклад, `valorant-trio-bot`), надійний пароль БД, найближчий регіон (наприклад, **Central EU (Frankfurt)**) і тариф **Free**.
3. Дочекайтесь ініціалізації проєкту (~1–2 хвилини).
4. У лівому меню відкрийте **SQL Editor** → натисніть **New query**.
5. Скопіюйте весь вміст файлу [`database/schema.sql`](database/schema.sql), вставте в редактор і натисніть **Run** (має з'явитися повідомлення `Success. No rows returned`).
6. Перейдіть у **Project Settings** (іконка шестерні внизу ліворуч) → **API** (або **API Keys**):
   - Скопіюйте **Project URL** → це ваш `SUPABASE_URL`.
   - Скопіюйте **service_role** ключ (секретний серверний ключ, який безпечно обходить RLS) → це ваш `SUPABASE_KEY`. *(Ніколи не публікуйте `service_role` ключ у відкритих репозиторіях!)*

---

### Крок 2. Отримання Discord Bot Token та ID каналу

1. Відкрийте [Discord Developer Portal](https://discord.com/developers/applications) і натисніть **New Application**.
2. Задайте ім'я застосунку (наприклад, `Valorant Trio Coach`) та створіть його.
3. Перейдіть у вкладку **Bot**:
   - Натисніть **Reset Token** (або **Add Bot**) та скопіюйте токен → це ваш `DISCORD_TOKEN`.
   - У секції **Privileged Gateway Intents** увімкніть **Presence Intent** та **Server Members Intent** (потрібні для сповіщень про запуск Valorant) і збережіть зміни.
4. Перейдіть у вкладку **OAuth2** → **URL Generator**:
   - У секції **Scopes** відмітьте: `bot` та `applications.commands`.
   - У секції **Bot Permissions** відмітьте: `View Channels`, `Send Messages`, `Embed Links`, `Read Message History`.
   - Скопіюйте згенероване посилання внизу, відкрийте його в браузері та додайте бота на свій Discord-сервер.
5. Отримайте `REPORT_CHANNEL_ID`:
   - У налаштуваннях Discord увімкніть **Розширені → Режим розробника (Developer Mode)**.
   - Клацніть правою кнопкою миші по текстовому каналу, куди бот має надсилати пост-матч звіти, і оберіть **Копіювати ID каналу (Copy Channel ID)**.

---

### Крок 3. Отримання HenrikDev Valorant API Key

1. Приєднайтеся до офіційного Discord-сервера HenrikDev (посилання є на [docs.henrikdev.xyz](https://docs.henrikdev.xyz/)).
2. Знайдіть канал отримання API-ключа (зазвичай `#api-key` або команда в каналі бота HenrikDev) і згенеруйте безкоштовний **Basic Key** формату `HDEV-...`.
3. Скопіюйте ключ → це ваш `HENRIK_API_KEY`.

---

### Крок 4. Локальний запуск (для тестування)

1. Клонуйте репозиторій та створіть віртуальне середовище Python 3.11+:
   ```bash
   python -m venv .venv
   # Windows:
   .venv\Scripts\activate
   # Linux / macOS:
   source .venv/bin/activate
   ```
2. Встановіть залежності:
   ```bash
   pip install -r requirements.txt
   ```
3. Створіть файл `.env` на основі `.env.example` і заповніть свої ключі:
   ```bash
   cp .env.example .env
   ```
4. Запустіть бота:
   ```bash
   python bot.py
   ```
5. У Discord виконайте `/setup_player` для кожного з 3 гравців вашого тріо. Після реєстрації всіх 3 гравців авто-трекер почне автоматично відстежувати ваші спільні рейтингові матчі.

---

### Крок 5. Безкоштовний деплой 24/7 через GitHub (Koyeb або Render)

Спочатку завантажте код у приватний або публічний репозиторій на GitHub (**переконайтесь, що файл `.env` не потрапив у Git — він доданий у `.gitignore`**).

#### Варіант A: Koyeb Free Tier (рекомендовано — працює 24/7 без «засинання»)

1. Зареєструйтеся на [koyeb.com](https://www.koyeb.com/) через GitHub.
2. Натисніть **Create Service** → **Web Service** → оберіть **GitHub** і ваш репозиторій.
3. У секції **Builder** оберіть **Dockerfile** (Koyeb автоматично підхопить `Dockerfile` із кореня проєкту).
4. Оберіть тариф **Free (Eco Nano)** та регіон **Frankfurt (fra)** або **Washington (was)**.
5. У секції **Environment variables** додайте всі змінні з `.env.example`:
   - `DISCORD_TOKEN`
   - `HENRIK_API_KEY`
   - `REPORT_CHANNEL_ID`
   - `REGION` (наприклад, `eu`)
   - `SUPABASE_URL`
   - `SUPABASE_KEY`
   - `PORT` = `8080`
6. У секції **Exposed ports** переконайтеся, що вказано порт `8080` і шлях health-check `/`.
7. Натисніть **Deploy**. За 2–3 хвилини бот запуститься, пройде health-check і працюватиме 24/7.

#### Варіант B: Render Free Tier

1. Зареєструйтеся на [render.com](https://render.com/) через GitHub.
2. Натисніть **New +** → **Web Service** → підключіть ваш GitHub-репозиторій.
3. Оберіть:
   - **Language / Runtime:** `Docker`
   - **Instance Type:** `Free`
4. У розділі **Environment Variables** додайте `DISCORD_TOKEN`, `HENRIK_API_KEY`, `REPORT_CHANNEL_ID`, `REGION`, `SUPABASE_URL`, `SUPABASE_KEY` (`PORT` Render задає автоматично, бот підхопить його з env).
5. У **Health Check Path** залиште `/`.
6. Натисніть **Create Web Service**.
7. *(Важливо для Render Free Tier):* Render присипає безкоштовні Web-сервіси після 15 хвилин відсутності вхідних HTTP-запитів. Щоб бот працював 24/7, додайте безкоштовний монітор на [UptimeRobot](https://uptimerobot.com/) або [cron-job.org](https://cron-job.org/), який кожні **10 хвилин** робитиме `GET`-запит на ваш URL `https://<your-service>.onrender.com/`.

---

## Ліцензія

Проєкт створено для особистого/командного використання. Не є офіційним продуктом Riot Games.
