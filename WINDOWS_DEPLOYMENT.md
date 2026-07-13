# WireTech CRM: Windows Server production runbook

Целевая схема: IIS принимает `HTTPS :443` и WebSocket, ARR/URL Rewrite проксирует на
Uvicorn `127.0.0.1:8001`; PostgreSQL слушает локальный `5432`; NSSM управляет двумя
службами `WireTechCRM-Web` и `WireTechCRM-Scheduler`. Встроенный scheduler в production
запрещён. Внешняя публикация без TLS не поддерживается.

## 1. Подготовка

Установите Python 3.12 x64, PostgreSQL 16+, IIS, IIS WebSocket Protocol, URL Rewrite 2,
Application Request Routing 3 и NSSM. В IIS Manager откройте сервер → Application Request
Routing Cache → Server Proxy Settings → Enable proxy. В URL Rewrite → View Server Variables
разрешите `HTTP_X_FORWARDED_PROTO` и `HTTP_X_FORWARDED_HOST`.

Создайте отдельную локальную или доменную service account без интерактивного входа, например
`DOMAIN\svc_wiretech`. Не используйте LocalSystem. Разместите приложение, venv и данные на
локальном NTFS-диске с абсолютными путями, например:

```powershell
$Root = "C:\Apps\WireTechCRM"
cd $Root
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements-prod.txt
Copy-Item .env.example .env
New-Item -ItemType Directory -Force data\attachments,data\avatars,logs,backups
```

Сгенерируйте уникальные secrets, задайте production-параметры в `.env`, затем ограничьте ACL:

```powershell
icacls C:\Apps\WireTechCRM /inheritance:r
icacls C:\Apps\WireTechCRM /grant:r "Administrators:(OI)(CI)F" "SYSTEM:(OI)(CI)F" "DOMAIN\svc_wiretech:(OI)(CI)RX"
icacls C:\Apps\WireTechCRM\data C:\Apps\WireTechCRM\logs C:\Apps\WireTechCRM\backups /grant "DOMAIN\svc_wiretech:(OI)(CI)M"
icacls C:\Apps\WireTechCRM\.env /inheritance:r /grant:r "Administrators:F" "SYSTEM:F" "DOMAIN\svc_wiretech:R"
```

Для backup создайте `%APPDATA%\postgresql\pgpass.conf` в профиле service account со строкой
`127.0.0.1:5432:wiretech_crm:wiretech:<password>` и ACL только этой учётной записи. Пароли
никогда не передавайте аргументами командной строки и не храните в Task Scheduler arguments.

## 2. База и миграции

`setup_db.ps1` не меняет `pg_hba.conf` и не включает `trust`. Аутентификация администратора
PostgreSQL выполняется штатно (prompt/pgpass):

```powershell
.\scripts\setup_db.ps1 -PgBin "C:\Program Files\PostgreSQL\16\bin" -DatabaseHost 127.0.0.1 -DatabasePort 5432
.\.venv\Scripts\python.exe -m alembic upgrade head
```

В production `WIRETECH_DB_BOOTSTRAP=0`; миграции запускаются только оператором до старта web.

## 3. NSSM

В elevated PowerShell:

```powershell
.\scripts\install_nssm.ps1 -NssmPath C:\Tools\nssm\nssm.exe -AppRoot C:\Apps\WireTechCRM
services.msc
```

Во вкладке **Log On** обеих служб назначьте `DOMAIN\svc_wiretech`, затем:

```powershell
.\scripts\service_control.ps1 -Action start
.\scripts\service_control.ps1 -Action status
```

Web запускает `python -m backend.production_web` без reload и слушает только loopback.
Scheduler запускает `python -m backend.sla_worker`; process-level и job-level PostgreSQL
advisory locks не дают запустить два экземпляра.

## 4. IIS, WebSocket и TLS

Создайте IIS Site с physical path `C:\Apps\WireTechCRM`, HTTPS binding `*:443:<hostname>` и
сертификатом из доверенного корпоративного/публичного CA. Удалите HTTP binding либо настройте
отдельный сайт с redirect 301 на HTTPS. Корневой `web.config` проксирует HTTP и WebSocket на
`127.0.0.1:8001`. В ARR задайте proxy timeout не меньше 120 секунд и включите preserve host
header. App Pool: `No Managed Code`, Integrated, отдельная identity только с Read к корню.

Firewall:

```powershell
New-NetFirewallRule -DisplayName "WireTech CRM HTTPS" -Direction Inbound -Protocol TCP -LocalPort 443 -Action Allow
```

Не открывайте наружу `8001` и `5432`. Если PostgreSQL удалённый, ограничьте `5432` конкретными
адресами приложений и используйте TLS PostgreSQL. Backend доверяет forwarded headers только
от `127.0.0.1`.

## 5. Проверка и мониторинг

```powershell
Invoke-RestMethod http://127.0.0.1:8001/api/health/live
Invoke-RestMethod http://127.0.0.1:8001/api/health/ready
Invoke-RestMethod https://crm.example.local/api/health/ready
Get-Content .\logs\web.jsonl -Tail 10
Get-Content .\logs\scheduler.jsonl -Tail 10
```

`live` проверяет процесс и версию. `ready` публично возвращает только состояния DB, writable
attachments/avatars и scheduler; HTTP 503 означает неготовность. Детальный `/api/health`
требует сессию. Настройте Task Scheduler от service account каждые 5 минут:

```text
Program: powershell.exe
Arguments: -NoProfile -NonInteractive -ExecutionPolicy Bypass -File C:\Apps\WireTechCRM\scripts\health_monitor.ps1 -Url https://crm.example.local/api/health/ready -LogPath C:\Apps\WireTechCRM\logs\health-monitor.log
Start in: C:\Apps\WireTechCRM
```

Код `0` — healthy, `2` — ошибка; Task Scheduler может уведомлять по ненулевому Last Run Result.

## 6. Backup и restore

Ежедневная задача backup (service account, «Run whether user is logged on or not»):

```powershell
powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File C:\Apps\WireTechCRM\scripts\backup.ps1 -PgBin "C:\Program Files\PostgreSQL\16\bin" -BackupRoot D:\WireTechBackups -RetentionDays 30
```

Backup содержит `pg_dump -Fc`, ZIP attachments/avatars, metadata и SHA-256. Успех — код `0`,
ошибка — `1`. Копируйте завершённые каталоги на отдельный носитель и регулярно тестируйте restore.

Restore требует downtime и явного подтверждения:

```powershell
.\scripts\service_control.ps1 -Action stop
.\scripts\restore.ps1 -BackupPath D:\WireTechBackups\wiretech-YYYYMMDD-HHMMSS -PgBin "C:\Program Files\PostgreSQL\16\bin"
.\.venv\Scripts\python.exe -m alembic upgrade head
.\scripts\service_control.ps1 -Action start
Invoke-RestMethod https://crm.example.local/api/health/ready
```

Скрипт проверяет SHA-256 и отказывается работать при запущенных службах. Для automation требуется
явный `-ConfirmRestore`. При ошибке БД может быть частично восстановлена — службы не запускать,
повторить restore из проверенного backup. Предыдущие файловые каталоги сохраняются с суффиксом
`.pre-restore-*` до ручной проверки.

## 7. Upgrade и rollback

1. Создать backup и проверить код `0`.
2. Остановить scheduler, затем web.
3. Сохранить текущий release-каталог и `.env`; распаковать новый release без перезаписи `.env/data`.
4. Обновить venv: `python -m pip install -r requirements-prod.txt`.
5. Выполнить `alembic upgrade head`, запустить web и scheduler, проверить ready/logs/WebSocket.
6. При rollback остановить службы, восстановить прежний код и зависимости. Если новая миграция
   несовместима, предпочтительно восстановить полный pre-upgrade backup; `alembic downgrade`
   применять только если конкретная миграция явно проверена как обратимая.
7. После rollback проверить login, создание/скачивание вложения, WebSocket chat и один цикл SLA.

## 8. Инцидент

При 503 смотрите `checks` ready и JSONL logs по `request_id`. Для DB проверьте службу PostgreSQL,
подключение `SELECT 1` и pg_hba; для storage — свободное место и Modify ACL; для scheduler —
службу, `data\scheduler-status.json`, stale threshold и advisory-lock error. Не публикуйте `.env`,
pgpass, dumps или логи в тикетах без очистки.
