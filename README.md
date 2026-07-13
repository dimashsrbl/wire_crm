# WireTech CRM / TaskFlow

On-premise CRM для WireTech: заявки, согласования, SLA, чаты, audit, интеграция с AI Platform.

## Стек

- **Backend:** FastAPI, SQLAlchemy, PostgreSQL
- **Frontend:** HTML + Tailwind CDN + vanilla JS
- **Фон:** APScheduler (SLA worker), WebSocket (чаты)

## Быстрый старт (development)

### PostgreSQL

**Вариант A — Docker** (если установлен):

```powershell
docker compose up -d
```

**Вариант B — локальный PostgreSQL:**

1. Установите PostgreSQL 16+
2. Создайте БД и пользователя:

```sql
CREATE USER wiretech WITH PASSWORD 'wiretech';
CREATE DATABASE wiretech_crm OWNER wiretech;
```

3. Безопасно создайте роль/БД через `scripts/setup_db.ps1` и укажите URL в `.env`.

### Запуск приложения

```powershell
cd C:\Users\adminwt\Desktop\Dimash\wiretech-crm

# Виртуальное окружение
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Настройки
copy .env.example .env

# Запуск development (таблицы и demo seed создаются автоматически)
py -m backend.main
```

Откройте **http://127.0.0.1:8001**

## Тестовые пользователи

| Логин | Пароль | Роль |
|-------|--------|------|
| admin | admin123 | admin |
| director | dir123 | management |
| head_wh | wh123 | head (склад) |
| wh1 | wh1123 | employee (склад) |

## Порты

- CRM development/backend IIS: `127.0.0.1:8001`.
- Production public endpoint: только IIS TLS `:443`.
- PostgreSQL Windows: `127.0.0.1:5432`; Docker compose публикует контейнер на `127.0.0.1:5433`.
- AI Platform: `127.0.0.1:8000`.

Backend `8001` и PostgreSQL не должны быть доступны извне.

## Модули

- Заявки + state machine (полный цикл)
- Inbox, Kanban, календарь, дашборд
- SLA worker (75% / 100% / 150%)
- Чаты: #general, отделы, DM, заявки
- Audit log (append-only)
- Интеграция с aitech (`/api/integration/*`)

## Тесты

```powershell
pytest tests/
python -m compileall backend
ruff check backend tests
```

## Production на Windows Server

Полный install/upgrade/rollback/backup/restore/incident runbook: [WINDOWS_DEPLOYMENT.md](WINDOWS_DEPLOYMENT.md).
Основной production-вариант — IIS ARR + URL Rewrite + WebSocket + TLS перед Uvicorn и две NSSM
службы:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-prod.txt
.\.venv\Scripts\python.exe -m alembic upgrade head
.\scripts\install_nssm.ps1 -NssmPath C:\Tools\nssm\nssm.exe -AppRoot C:\Apps\WireTechCRM
.\scripts\service_control.ps1 -Action start
Invoke-RestMethod https://crm.example.local/api/health/ready
```

Entrypoints:

- web: `python -m backend.production_web` — без reload, один ASGI process, WebSocket;
- SLA: `python -m backend.sla_worker` — отдельный process, exactly-one advisory lock.

Health:

- `GET /api/health/live` — публичный liveness;
- `GET /api/health/ready` — публичный readiness без путей/ошибок/secrets;
- `GET /api/health` — детали scheduler, требует авторизацию.

Логи JSONL находятся в `WIRETECH_LOG_DIR`, содержат request ID, duration, user/path/status и
SLA start/finish/error; файлы ротируются. NSSM stdout/stderr также ротируются отдельно.

Backup и restore:

```powershell
.\scripts\backup.ps1 -BackupRoot D:\WireTechBackups -RetentionDays 30
.\scripts\service_control.ps1 -Action stop
.\scripts\restore.ps1 -BackupPath D:\WireTechBackups\wiretech-YYYYMMDD-HHMMSS
```

Пароли передаются только через защищённый `.env`/PostgreSQL pgpass, не через arguments. Restore
проверяет SHA-256, требует подтверждение и остановленные службы. Внешний deployment этим
репозиторием автоматически не выполняется.
