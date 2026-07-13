# Operations TODO / статус

Дата актуализации: 2026-07-13. Основная production-платформа — Windows Server + IIS + NSSM.
Внешний deployment не выполнялся: credentials и доступ к серверу не предоставлены.

## Этап 1 — готово в репозитории

- [x] Безопасность: production validation, Argon2, rate limit, CSRF, file validation.
- [x] Вложения: список, скачивание, удаление, quotas; отдельные attachments/avatars paths.
- [x] SLA: правила/CRUD, standalone worker, process/job PostgreSQL advisory locks.
- [x] Production health:
  - публичный `/api/health/live`;
  - публичный `/api/health/ready` с `SELECT 1`, writable attachments/avatars, scheduler heartbeat;
  - авторизованный `/api/health` с версией и детальным scheduler last-run status.
- [x] Structured JSONL logging: request ID response header, duration, user/path/status,
  SLA start/finish/error, size-based rotation для web/scheduler и NSSM stdout/stderr.
- [x] Production entrypoints:
  - `python -m backend.production_web` без reload;
  - `python -m backend.sla_worker` отдельной службой;
  - `requirements-prod.txt`.
- [x] Windows deployment:
  - IIS ARR + URL Rewrite + WebSocket + TLS `web.config`;
  - NSSM install/start/stop/restart scripts;
  - service account, ACL, firewall, absolute paths и ports описаны в `WINDOWS_DEPLOYMENT.md`.
- [x] Backup/restore:
  - `pg_dump -Fc`, attachments, avatars, metadata/SHA-256, retention, exit codes;
  - restore требует confirmation и остановленные службы, поддерживает configurable paths;
  - passwords не передаются аргументами.
- [x] `setup_db.ps1`: без `trust`/редактирования pg_hba, без hardcoded project path,
  параметры PostgreSQL/role/database и hidden password input.
- [x] `health_monitor.ps1`: Task Scheduler compatible logging и коды `0/2`.
- [x] Runbook: install, upgrade, rollback, backup, restore, monitoring, incident response.
- [x] `.gitignore`: attachments, avatars, scheduler status, logs, backups, secrets.
- [ ] Фактическая установка на Windows Server, TLS binding, service account и firewall —
  выполнить оператору по runbook после выдачи credentials.
- [ ] Проверить restore на отдельном staging PostgreSQL и зафиксировать RTO/RPO —
  инфраструктурная приёмка.

## Этап 2 — функциональность приложения

- [x] Realtime notifications/polling.
- [x] Kanban drag-and-drop и фильтры.
- [x] Chat/DM/WebSocket reconnect/Enter.
- [x] Наблюдатели.
- [x] Динамические формы.

## Этап 3 — зрелость

- [ ] Email-уведомления.
- [x] Расширенные отчёты/экспорт: SLA по отделам/типам, просрочки,
  эскалации, нагрузка, KPI, сравнение периодов и CSV.
- [x] Alembic migrations.
- [x] Automated tests и production health monitor.
- [ ] LDAP/import users.

## Перед production cutover

1. Заполнить production `.env` уникальными secrets и абсолютными путями.
2. Выполнить `alembic upgrade head`, установить две NSSM службы под service account.
3. Настроить IIS/TLS и открыть только `443`; `8001/5432` оставить закрытыми.
4. Запустить backup, тестовый restore и health monitor.
5. Проверить login, upload/download, WebSocket и один SLA cycle; сохранить evidence/logs.

## Локальная приёмка 2026-07-13

- [x] Рабочая БД обновлена до `0002_backend_completion (head)`.
- [x] Чистая установка обеих Alembic-миграций проверена в изолированной
  PostgreSQL-схеме; схема после проверки удалена.
- [x] `pg_dump -Fc` сформирован и прочитан через `pg_restore --list`
  (149 записей); временный backup удалён.
- [x] 37 автоматических тестов, Python compileall и Node syntax check прошли.
- [x] HTTP smoke: readiness, cookie/CSRF login/logout, admin API, отчёты и CSV.
- [x] Локальная CRM запущена на `http://127.0.0.1:8001`, readiness зелёный.
- [ ] Внешний Windows Server cutover остаётся операторской процедурой:
  требуются адрес сервера, service account, TLS-сертификат и административный доступ.