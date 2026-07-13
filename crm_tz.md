# WireTech CRM / TaskFlow — полное техническое задание

> **Версия:** 1.0  
> **Дата:** 2026-07-11  
> **Статус:** проектирование  
> **Связанный проект:** AI Platform WT (`aitech`) — интеграция через API, не монолит

---

## 1. Решение по архитектуре: отдельная директория — ДА

### 1.1. Структура на диске

```
Dimash/
├── aitech/                 ← текущая AI Platform (RAG, BOM, CAD, инженерные чаты)
│   ├── app/
│   ├── docs/               ← общая документная база (shared)
│   ├── data/
│   └── crm_tz.md           ← это ТЗ (ссылка для разработчиков)
│
└── wiretech-crm/           ← НОВЫЙ отдельный проект (задачи, согласования, чаты)
    ├── backend/
    ├── frontend/
    ├── shared/             ← контракты интеграции с aitech
    ├── data/
    └── docker-compose.yml  ← опционально
```

**Почему отдельно:**
- разные домены: «умный помощник» vs «операционная система компании»;
- разные циклы релизов (CRM можно обновлять без риска для RAG/CAD);
- проще масштабировать (CRM → PostgreSQL, AI остаётся на SQLite/GPU);
- интеграция через **контракт API**, а не общий код в одной кодовой базе.

**Что общее:**
- пользователи (SSO / синхронизация);
- папка `docs/` или общий file storage;
- audit-события (admin видит всё);
- возможность вызвать AI из карточки заявки.

### 1.2. Порты и сервисы (dev)

| Сервис | URL | Назначение |
|--------|-----|------------|
| AI Platform | `http://localhost:8000` | RAG, BOM, CAD, инженерские чаты |
| WireTech CRM | `http://localhost:8001` | Задачи, согласования, корп. чаты |
| Ollama | `http://localhost:11434` | общий для обоих (очередь GPU) |

---

## 2. Цель проекта

Создать **on-premise CRM/задачник** для производственной компании WireTech с 8 отделами, где:

1. любая межотдельная заявка проходит фиксированный маршрут согласования;
2. каждый шаг (кто, когда, что изменил) записывается в audit log;
3. есть сроки, SLA, просрочки, эскалации;
4. к заявкам прикрепляются документы (локальные + из общей базы AI);
5. есть общий чат компании, чаты отделов и личные 1-on-1;
6. admin/руководство видит дашборд и полные логи;
7. позже — интеграция с AI Platform WT (создание заявок голосом, поиск по docs, резюме задач).

---

## 3. Организационная модель

### 3.1. Отделы (фиксированный справочник v1)

| ID | Код | Название |
|----|-----|----------|
| 1 | `otk` | ОТК |
| 2 | `design` | Конструкторы |
| 3 | `accounting` | Бухгалтерия |
| 4 | `procurement` | Закуп |
| 5 | `production` | Цех |
| 6 | `warehouse` | Склад |
| 7 | `pm` | Проджект-менеджеры |
| 8 | `tech` | Технологи |
| 9 | `management` | Руководство |

> Отдел `management` — инициатор межотдельных поручений + просмотр всей компании.

### 3.2. Роли пользователей

| Роль | Код | Описание |
|------|-----|----------|
| Сотрудник | `employee` | Создаёт заявки, выполняет назначенные задачи |
| Начальник отдела | `head` | Принимает заявки в отдел, назначает исполнителя, проверяет результат |
| Руководство | `management` | Межотдельные поручения, дашборд, эскалации |
| Администратор | `admin` | Пользователи, отделы, матрица, audit, настройки |

**Правило:** один пользователь может быть в одном основном отделе + иметь роль `head` в этом отделе. Руководство и admin — отдельные флаги/роли.

### 3.3. Матрица «кто что видит»

| Данные | employee | head | management | admin |
|--------|----------|------|------------|-------|
| Свои заявки (инициатор) | ✓ | ✓ | ✓ | ✓ |
| Заявки своего отдела | — | ✓ | ✓ | ✓ |
| Все заявки компании | — | — | ✓ | ✓ |
| Audit log (полный) | — | — | частично | ✓ |
| Управление пользователями | — | — | — | ✓ |
| Общий чат | ✓ | ✓ | ✓ | ✓ |
| Личные чаты | ✓ | ✓ | ✓ | ✓ |

---

## 4. Бизнес-процесс (основной сценарий)

### 4.1. Диаграмма статусов

```
                    ┌─────────┐
                    │  draft  │ черновик
                    └────┬────┘
                         │ submit
                         ▼
                    ┌─────────┐
         ┌─────────│submitted│ ждёт принятия начальником
         │         └────┬────┘
         │ reject       │ accept
         ▼              ▼
    ┌─────────┐    ┌─────────┐
    │rejected │    │accepted │ принято, ждёт назначения
    └─────────┘    └────┬────┘
                        │ assign
                        ▼
                   ┌─────────┐
                   │assigned │ назначен исполнитель
                   └────┬────┘
                        │ start
                        ▼
                 ┌─────────────┐
                 │ in_progress │
                 └──────┬──────┘
                        │ submit_for_review
                        ▼
                   ┌─────────┐
         ┌─────────│ review  │ на проверке у начальника
         │         └────┬────┘
         │ revision     │ approve
         ▼              ▼
    ┌─────────┐    ┌───────────┐
    │revision │    │ completed │ выполнено, ждёт закрытия инициатором
    └────┬────┘    └─────┬─────┘
         │               │ close
         └─► in_progress ▼
                    ┌─────────┐
                    │ closed  │ архив
                    └─────────┘

Параллельные флаги (не заменяют статус):
  overdue     — просрочен срок
  escalated   — эскалировано по SLA
```

### 4.2. Роли на каждом этапе

| Этап | Действие | Кто |
|------|----------|-----|
| Создание | Заполнить форму, вложения | Инициатор (любой) |
| Отправка | `draft → submitted` | Инициатор |
| Принятие | `submitted → accepted` или reject | head целевого отдела |
| Назначение | Выбрать исполнителя, срок | head целевого отдела |
| Работа | `assigned → in_progress` | Исполнитель |
| Сдача | `in_progress → review` | Исполнитель |
| Проверка | `review → completed` или revision | head |
| Закрытие | `completed → closed` | Инициатор |
| Эскалация | При нарушении SLA | Система → head → management |

### 4.3. Правила изменения данных

- После `submitted` **нельзя** менять: целевой отдел, тип заявки, критичные поля шаблона.
- Изменение — только через действие **«Запрос изменений»** с комментарием и записью в audit.
- Отклонение (`rejected`) — обязателен комментарий с причиной.

---

## 5. Функциональные требования

### 5.1. Модуль «Заявки» (Requests)

#### FR-001. Создание заявки
- Выбор **типа заявки** (шаблон с полями).
- Выбор **целевого отдела**.
- Заголовок, описание, приоритет (`low` / `normal` / `high` / `urgent`).
- Срок исполнения (`due_at`) — обязателен или вычисляется из SLA-правила.
- Вложения (файлы).
- Ссылка на документ из общей базы (`external_doc_id` из AI Platform).
- Чеклист подзадач (опционально).
- Сохранение как черновик или сразу отправка.

#### FR-002. Нумерация
- Формат: `WT-YYYY-NNNN` (например `WT-2026-0142`).
- Автоинкремент в рамках года, уникальный индекс в БД.

#### FR-003. Inbox (входящие)
- **Мне на исполнение** — заявки, где я assignee.
- **На принятие** — `submitted`, head моего отдела.
- **На проверке** — `review`, head моего отдела.
- **Мои заявки** — где я инициатор.
- **Просроченные** — `overdue=true`.
- **Эскалированные** — `escalated=true`.

#### FR-004. Карточка заявки
- Все поля + текущий статус + SLA-таймер.
- Участники: инициатор, head, исполнитель, наблюдатели.
- Лента активности (комментарии + системные события).
- Вкладка «Файлы».
- Вкладка «История статусов».
- Вкладка «Audit» (для head/management/admin).
- Кнопки действий — только разрешённые для текущей роли и статуса.

#### FR-005. Комментарии
- Текст + @упоминание пользователя.
- Прикрепление файла к комментарию.
- Системные комментарии при смене статуса (автоматически).

#### FR-006. Наблюдатели (watchers)
- Инициатор и head — автоматически.
- Можно добавить других сотрудников (read-only доступ к заявке).

### 5.2. Модуль «Типы заявок» (Request Types)

#### FR-010. Шаблоны
- Админ создаёт типы: «Выдача со склада», «Закуп оборудования», «Акт ОТК» и т.д.
- Поля шаблона (JSON schema):
  ```json
  {
    "fields": [
      {"key": "part_number", "label": "Артикул", "type": "text", "required": true},
      {"key": "quantity", "label": "Количество", "type": "number", "required": true},
      {"key": "project", "label": "Проект", "type": "select", "options": ["SOVA", "CTIS"]}
    ]
  }
  ```
- Привязка к **целевому отделу по умолчанию**.
- SLA по умолчанию (часы/дни).

#### FR-011. Стартовый набор типов

| Тип | Отдел | SLA |
|-----|-------|-----|
| Выдача материалов | Склад | 8 ч |
| Приёмка на склад | Склад | 4 ч |
| Запуск партии | Цех | 1 раб. день |
| Акт несоответствия | ОТК | 8 ч |
| Изменение чертежа | Конструкторы | 2 раб. дня |
| Изменение техпроцесса | Технологи | 2 раб. дня |
| Заявка на закуп | Закуп | 2 раб. дня |
| Счёт на оплату | Бухгалтерия | 1 раб. день |
| Статус проекта | PM | 4 ч |
| Межотдельное поручение | любой | 3 раб. дня |

### 5.3. Модуль SLA и эскалаций

#### FR-020. SLA-правила
- На каждый тип заявки и/или статус — лимит времени.
- Рабочие часы: пн–пт 09:00–18:00 (настраивается admin).
- Праздники — опционально (v2).

#### FR-021. Предупреждения
- **75% SLA** — push-уведомление исполнителю и head.
- **100% SLA** — флаг `overdue`, уведомление head.
- **150% SLA** — эскалация в `management`, флаг `escalated`.

#### FR-022. First Response SLA
- Head обязан ответить (accept/reject/request_info) на `submitted` в течение **1 рабочего дня**.
- Нарушение → уведомление management + запись в отчёт.

#### FR-023. Фоновый worker
- Cron/фоновая задача каждые 5 минут: проверка SLA, проставление флагов, отправка уведомлений.
- Реализация: `APScheduler` или отдельный `worker.py`.

### 5.4. Модуль «Документы и вложения»

#### FR-030. Вложения к заявке
- Форматы: PDF, XLSX, PNG, JPG, DOCX, TXT, MD.
- Max размер: 50 MB (настраивается).
- Хранение: `data/attachments/{request_id}/{uuid}_{filename}`.
- Метаданные в БД: кто загрузил, когда, размер, mime.

#### FR-031. Связь с общей базой AI Platform
- Поле `linked_doc_id` — ID документа из `aitech` (`documents.id`).
- Поле `linked_doc_source` — путь или URL для скачивания через AI API.
- В UI: кнопка «Привязать из базы знаний» → модальное окно со списком docs (через integration API).

#### FR-032. Версионность (v2)
- При замене файла — новая версия, старая не удаляется.

### 5.5. Модуль «Чаты»

#### FR-040. Общий чат компании
- Канал `#general` — все авторизованные пользователи.
- Закрепление сообщений — только management/admin.
- Прикрепление файлов и ссылок на заявки (`#WT-2026-0142` → кликабельная ссылка).

#### FR-041. Чат отдела
- Канал `#warehouse`, `#production` и т.д.
- Участники: сотрудники отдела + management + admin.

#### FR-042. Личный чат 1-on-1
- Любой пользователь может начать DM с любым (настраивается admin: on/off).

#### FR-043. Чат заявки
- Автосоздание при `submit`.
- Участники: инициатор, head, assignee, watchers.
- Realtime через WebSocket.

#### FR-044. Realtime
- WebSocket endpoint: `/ws/chat/{channel_id}`.
- Fallback: polling каждые 10 сек (если WS недоступен).

### 5.6. Модуль «Уведомления»

#### FR-050. Типы
- `request.assigned` — вам назначена задача
- `request.submitted_to_dept` — новая заявка в отдел
- `request.review_needed` — на проверке
- `request.completed` — выполнено, закройте
- `sla.warning` — 75% SLA
- `sla.overdue` — просрочка
- `sla.escalated` — эскалация
- `chat.message` — новое сообщение

#### FR-051. Каналы доставки
- In-app (колокольчик в UI) — обязательно v1.
- Email — опционально v2.
- Browser push — опционально v2.

### 5.7. Модуль «Audit Log»

#### FR-060. Append-only журнал
- **Нельзя** удалять или редактировать записи.
- Каждое действие = одна запись.

#### FR-062. Схема события

```json
{
  "id": "uuid",
  "at": "2026-07-11T15:30:00+05:00",
  "actor_id": "user-uuid",
  "actor_login": "petrov",
  "actor_role": "employee",
  "action": "request.status_changed",
  "entity_type": "request",
  "entity_id": "WT-2026-0142",
  "before": {"status": "in_progress", "assignee_id": null},
  "after": {"status": "review", "assignee_id": "uuid"},
  "ip": "192.168.1.50",
  "user_agent": "Mozilla/5.0...",
  "meta": {"comment": "Готово, фото приложил"}
}
```

#### FR-063. Обязательные action-типы

```
auth.login / auth.logout
user.created / user.updated / user.deleted
department.updated
request.created / request.updated / request.status_changed
request.assigned / request.commented
attachment.uploaded / attachment.deleted
sla.warning / sla.overdue / sla.escalated
chat.message_sent
integration.ai_query
admin.settings_changed
```

#### FR-064. UI для admin
- Таблица с фильтрами: дата, пользователь, action, entity.
- Экспорт CSV.
- Поиск по `entity_id` (номер заявки).

### 5.8. Модуль «Дашборд и отчёты»

#### FR-070. Дашборд руководства
- Открытые / закрытые за период (7 / 30 / 90 дней).
- % просрочек по отделам (bar chart).
- Среднее время: submit → accept → assign → complete → close.
- Топ-5 «узких мест» (статусы, где застревают > SLA).
- Нагрузка по исполнителям.

#### FR-071. Kanban
- Колонки = статусы.
- Фильтр по отделу.
- Drag-and-drop смены статуса (только разрешённые переходы).

#### FR-072. Календарь
- Заявки с `due_at` на timeline.
- Цвет: зелёный / жёлтый (75% SLA) / красный (overdue).

### 5.9. Модуль «Администрирование»

#### FR-080. Пользователи
- CRUD: логин, пароль, имя, отдел, роль.
- Нельзя удалить последнего admin.
- Нельзя удалить себя.
- При удалении — деактивация (soft delete) или hard delete с переносом заявок (v1: hard + audit).

#### FR-081. Отделы
- Справочник 8+1 отделов (редактирование названия admin).
- Назначение head отдела.

#### FR-082. Матрица согласований (v2)
- Правила маршрутизации по типу заявки.
- v1: маршрут = «целевой отдел → head этого отдела».

---

## 6. Интеграция с AI Platform WT (aitech)

### 6.1. Принцип

```
wiretech-crm                          aitech (AI Platform)
     │                                      │
     │  GET /api/integration/docs           │
     │ ────────────────────────────────────►│
     │                                      │
     │  POST /api/integration/ai/query      │
     │  {request_context, question}         │
     │ ────────────────────────────────────►│
     │                                      │
     │  POST /api/integration/events        │
     │  {event: request.created, ...}       │
     │ ────────────────────────────────────►│  (webhook, опционально)
     │                                      │
     └──────── shared: JWT / users / docs/ ─┘
```

### 6.2. Shared Auth (v1 — простой вариант)

**Вариант A (рекомендуется для старта):** CRM имеет **свою** таблицу users, но admin синхронизирует вручную или скриптом.

**Вариант B (целевой):** общий `shared-auth` пакет:
```
shared/
├── auth/
│   ├── jwt.py          # общая подпись JWT
│   ├── password.py     # pbkdf2 (как в aitech)
│   └── models.py
└── integration/
    ├── events.py       # схема audit-событий
    └── docs.py         # ссылка на doc_id
```

- Один `WIRETECH_JWT_SECRET` в `.env` обоих проектов.
- CRM принимает токен, выданный AI Platform (или наоборот).
- Пользователь логинится один раз → SSO cookie / token.

### 6.3. API-контракт интеграции (aitech добавляет endpoints)

#### AI Platform — новые endpoints (добавить в `aitech/app/main.py` позже)

```
GET  /api/integration/health
GET  /api/integration/users/{id}
GET  /api/integration/docs                    # список документов (admin)
GET  /api/integration/docs/{doc_id}/meta
POST /api/integration/ai/query
     Body: {
       "question": "какой клиренс COBRA II?",
       "context": {
         "request_id": "WT-2026-0142",
         "request_title": "Подготовка SOVA-50",
         "department": "warehouse"
       }
     }
     Response: {"answer": "...", "sources": [...]}

POST /api/integration/events                  # webhook от CRM (опционально)
     Headers: X-WireTech-Signature: hmac-sha256
     Body: {"event": "request.overdue", "payload": {...}}
```

#### CRM — integration client

```
crm/backend/integration/
├── ai_client.py       # вызов AI query
├── docs_client.py     # список docs
└── config.py          # AI_BASE_URL, INTEGRATION_SECRET
```

Env CRM:
```env
WIRETECH_AI_URL=http://localhost:8000
WIRETECH_INTEGRATION_SECRET=change-me-shared-secret
WIRETECH_DOCS_DIR=../aitech/docs          # общая папка (опционально)
```

Env AI:
```env
WIRETECH_INTEGRATION_SECRET=change-me-shared-secret
WIRETECH_CRM_URL=http://localhost:8001
```

### 6.4. Сценарии интеграции (фазы)

| Фаза | Сценарий |
|------|----------|
| v1 | Привязка документа из docs/ к заявке (ссылка) |
| v1 | Admin CRM видит audit AI-запросов (если включено) |
| v2 | Кнопка «Спросить AI» в карточке заявки |
| v2 | «Создать заявку через AI» — NLP → форма |
| v3 | AI резюме: «что сделано по WT-2026-0142» |
| v3 | Автоподсказка SLA/регламента из docs |

### 6.5. Общая папка docs/

```
aitech/docs/          ← master (AI индексирует)
     ▲
     │ read + link
wiretech-crm          ← не дублирует, только ссылки linked_doc_id
```

- CRM **не** переиндексирует docs сам (v1).
- Загрузка нового документа — через admin AI Platform (как сейчас).
- CRM хранит только `linked_doc_id` + `linked_doc_title`.

---

## 7. Нефункциональные требования

### 7.1. Развёртывание
- On-premise, Windows Server / Linux.
- Python 3.11+, FastAPI, SQLite (v1) → PostgreSQL (v2).
- Frontend: HTML + Tailwind + vanilla JS (как aitech) или React (v2).
- Без обязательного интернета (кроме CDN Tailwind — можно локально).

### 7.2. Производительность
- До 100 одновременных пользователей на одном сервере.
- Отклик API < 300 ms (p95) без тяжёлых отчётов.
- WebSocket: до 500 сообщений/мин в general chat.

### 7.3. Безопасность
- PBKDF2 пароли (как в aitech).
- Bearer JWT / session token.
- HTTPS в production.
- Проверка прав на каждый endpoint.
- Rate limit: 100 req/min на пользователя.
- Audit log — append-only.

### 7.4. Резервное копирование
- `data/crm.db` + `data/attachments/` — ежедневный backup.
- Audit log включать в backup обязательно.

---

## 8. Модель данных (ER)

### 8.1. Таблицы

```sql
-- Справочники
departments (id, code, name, created_at)
users (id, login, password_hash, display_name, role, department_id, is_active, created_at)
department_heads (department_id, user_id)   -- head отдела

-- Заявки
request_types (id, code, name, target_department_id, form_schema_json, default_sla_hours, is_active)
requests (
  id, number, type_id, title, description, status,
  priority, initiator_id, target_department_id,
  head_id, assignee_id,
  due_at, sla_deadline_at,
  overdue, escalated,
  form_data_json,
  linked_doc_id, linked_doc_title,
  created_at, updated_at, closed_at
)
request_watchers (request_id, user_id)
request_checklist (id, request_id, title, is_done, sort_order)
request_comments (id, request_id, author_id, body, created_at)
request_attachments (id, request_id, filename, stored_path, mime, size, uploaded_by, created_at)
request_status_history (id, request_id, from_status, to_status, actor_id, comment, created_at)

-- SLA
sla_rules (id, request_type_id, status, limit_hours, warning_pct, escalate_to_role)

-- Audit
audit_events (id, at, actor_id, action, entity_type, entity_id, before_json, after_json, ip, meta_json)

-- Чаты
chat_channels (id, type, name, department_id, request_id, created_at)
chat_members (channel_id, user_id, joined_at)
chat_messages (id, channel_id, author_id, body, created_at, edited_at)

-- Уведомления
notifications (id, user_id, type, title, body, entity_type, entity_id, is_read, created_at)
```

### 8.2. Индексы (обязательные)

```sql
CREATE INDEX idx_requests_status ON requests(status);
CREATE INDEX idx_requests_assignee ON requests(assignee_id, status);
CREATE INDEX idx_requests_dept ON requests(target_department_id, status);
CREATE INDEX idx_requests_due ON requests(due_at) WHERE status NOT IN ('closed','rejected');
CREATE INDEX idx_audit_at ON audit_events(at);
CREATE INDEX idx_audit_actor ON audit_events(actor_id, at);
CREATE INDEX idx_notifications_user ON notifications(user_id, is_read);
```

---

## 9. API CRM (основные endpoints)

### 9.1. Auth
```
POST   /api/auth/login
POST   /api/auth/logout
GET    /api/auth/me
```

### 9.2. Users (admin)
```
GET    /api/users
POST   /api/users
PATCH  /api/users/{id}
DELETE /api/users/{id}
```

### 9.3. Departments
```
GET    /api/departments
PATCH  /api/departments/{id}          # admin: смена head
```

### 9.4. Request Types
```
GET    /api/request-types
POST   /api/request-types             # admin
PATCH  /api/request-types/{id}        # admin
```

### 9.5. Requests
```
GET    /api/requests                    # фильтры: status, dept, mine, overdue
POST   /api/requests                    # создать (draft или submit)
GET    /api/requests/{id}
PATCH  /api/requests/{id}               # редактировать draft
POST   /api/requests/{id}/submit
POST   /api/requests/{id}/accept        # head
POST   /api/requests/{id}/reject        # head
POST   /api/requests/{id}/assign        # head: {assignee_id, due_at}
POST   /api/requests/{id}/start         # assignee
POST   /api/requests/{id}/submit-review # assignee
POST   /api/requests/{id}/approve       # head
POST   /api/requests/{id}/revision      # head: {comment}
POST   /api/requests/{id}/close         # initiator
GET    /api/requests/{id}/history
POST   /api/requests/{id}/comments
POST   /api/requests/{id}/attachments
DELETE /api/requests/{id}/attachments/{aid}
```

### 9.6. Inbox (удобные агрегаты)
```
GET    /api/inbox/assigned
GET    /api/inbox/to-accept
GET    /api/inbox/to-review
GET    /api/inbox/my-requests
GET    /api/inbox/overdue
```

### 9.7. Dashboard
```
GET    /api/dashboard/summary?period=30d
GET    /api/dashboard/by-department
GET    /api/dashboard/overdue-list
```

### 9.8. Chat
```
GET    /api/chats/channels
POST   /api/chats/channels/dm           # {user_id}
GET    /api/chats/channels/{id}/messages
POST   /api/chats/channels/{id}/messages
WS     /ws/chat/{channel_id}
```

### 9.9. Notifications
```
GET    /api/notifications
POST   /api/notifications/read-all
POST   /api/notifications/{id}/read
```

### 9.10. Audit (admin)
```
GET    /api/audit?from=&to=&actor=&action=&entity_id=
GET    /api/audit/export.csv
```

### 9.11. Integration
```
GET    /api/integration/docs             # прокси к AI Platform
POST   /api/integration/ai/ask           # прокси AI query с контекстом заявки
```

---

## 10. Frontend — экраны

| # | Экран | URL | Доступ |
|---|-------|-----|--------|
| 1 | Login | `/login` | все |
| 2 | Inbox | `/` | auth |
| 3 | Создать заявку | `/requests/new` | auth |
| 4 | Карточка заявки | `/requests/{number}` | участники + head + management |
| 5 | Kanban | `/kanban` | head, management |
| 6 | Календарь | `/calendar` | head, management, pm |
| 7 | Дашборд | `/dashboard` | management, admin |
| 8 | Чаты | `/chat` | auth |
| 9 | Admin: пользователи | `/admin/users` | admin |
| 10 | Admin: типы заявок | `/admin/request-types` | admin |
| 11 | Admin: audit | `/admin/audit` | admin |
| 12 | Admin: настройки SLA | `/admin/sla` | admin |

**UI-стиль:** тёмная тема, Tailwind — единообразие с AI Platform WT.

---

## 11. Структура проекта wiretech-crm

```
wiretech-crm/
├── README.md
├── requirements.txt
├── .env.example
├── pyproject.toml                    # опционально
│
├── backend/
│   ├── main.py                       # FastAPI app, port 8001
│   ├── config.py                     # env settings
│   ├── db.py                         # SQLite + migrations
│   ├── auth.py                       # JWT, middleware
│   ├── access.py                     # RBAC checks
│   ├── audit.py                      # append-only logger
│   ├── state_machine.py              # request status transitions
│   ├── sla_worker.py                 # фоновая проверка SLA
│   │
│   ├── models/                       # Pydantic schemas
│   │   ├── user.py
│   │   ├── request.py
│   │   ├── chat.py
│   │   └── audit.py
│   │
│   ├── routers/
│   │   ├── auth.py
│   │   ├── users.py
│   │   ├── departments.py
│   │   ├── requests.py
│   │   ├── inbox.py
│   │   ├── dashboard.py
│   │   ├── chat.py
│   │   ├── notifications.py
│   │   ├── audit.py
│   │   └── integration.py
│   │
│   ├── services/
│   │   ├── request_service.py
│   │   ├── notification_service.py
│   │   └── chat_service.py
│   │
│   └── integration/
│       ├── ai_client.py
│       └── docs_client.py
│
├── frontend/
│   ├── templates/
│   │   └── index.html                # SPA-like или multi-page
│   └── static/
│       ├── app.js
│       └── styles.css
│
├── shared/                           # контракты с aitech
│   ├── integration_schema.json
│   └── README.md
│
├── scripts/
│   ├── init_db.py                    # создать таблицы + 8 отделов
│   ├── create_user.py
│   └── seed_request_types.py
│
├── data/
│   ├── crm.db                        # gitignore
│   └── attachments/                  # gitignore
│
└── tests/
    ├── test_state_machine.py
    ├── test_sla.py
    └── test_access.py
```

---

## 12. State Machine — разрешённые переходы (код)

```python
TRANSITIONS = {
    "draft":          ["submitted"],
    "submitted":      ["accepted", "rejected"],
    "accepted":       ["assigned", "rejected"],
    "assigned":       ["in_progress", "rejected"],
    "in_progress":    ["review", "rejected"],
    "review":         ["completed", "revision", "rejected"],
    "revision":       ["in_progress"],
    "completed":      ["closed"],
    "rejected":       [],   # терминальный
    "closed":         [],   # терминальный
}

ROLE_PERMISSIONS = {
    "submitted":      {"accepted", "rejected"}        : ["head"],
    "accepted":       {"assigned", "rejected"}        : ["head"],
    "assigned":       {"in_progress"}                 : ["assignee"],
    "in_progress":    {"review"}                      : ["assignee"],
    "review":         {"completed", "revision", "rejected"}: ["head"],
    "revision":       {"in_progress"}                 : ["assignee"],
    "completed":      {"closed"}                      : ["initiator", "management"],
    "draft":          {"submitted"}                    : ["initiator"],
}
```

Любой переход вне таблицы → HTTP 409 + запись попытки в audit.

---

## 13. План реализации по фазам

### Фаза 1 — MVP (4–6 недель) ★ старт здесь

- [ ] Скелет проекта `wiretech-crm/`
- [ ] БД: departments, users, requests, audit_events
- [ ] Auth (login/logout/me) — скопировать паттерн из aitech
- [ ] CRUD пользователей (admin)
- [ ] State machine заявок (полный цикл)
- [ ] Inbox + карточка заявки
- [ ] Вложения
- [ ] Audit log (запись + admin UI)
- [ ] Seed: 8 отделов + типы заявок

**Критерий готовности:** руководство создаёт заявку → склад принимает → исполнитель делает → head проверяет → инициатор закрывает. Всё в audit.

### Фаза 2 — Коммуникации (2–3 недели)

- [ ] Чат заявки
- [ ] Общий чат `#general`
- [ ] DM 1-on-1
- [ ] WebSocket realtime
- [ ] In-app уведомления

### Фаза 3 — SLA и аналитика (2–3 недели)

- [ ] SLA rules + worker
- [ ] Флаги overdue / escalated
- [ ] Дашборд management
- [ ] Kanban
- [ ] Календарь сроков

### Фаза 4 — Интеграция с AI Platform (2–4 недели)

- [ ] Shared JWT secret
- [ ] Endpoints в aitech `/api/integration/*`
- [ ] CRM: привязка docs по `linked_doc_id`
- [ ] Кнопка «Спросить AI» в карточке
- [ ] Единый admin audit (опционально)

### Фаза 5 — Зрелость

- [ ] PostgreSQL
- [ ] Матрица согласований
- [ ] Параллельные маршруты (закуп + бухгалтерия)
- [ ] Email-уведомления
- [ ] Экспорт отчётов Excel
- [ ] Мобильная адаптация

---

## 14. Команды для старта

```powershell
# 1. Создать проект рядом с aitech
cd C:\Users\adminwt\Desktop\Dimash
mkdir wiretech-crm
cd wiretech-crm

# 2. Виртуальное окружение
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install fastapi uvicorn python-multipart pydantic apscheduler

# 3. Первый запуск (после реализации Фазы 1)
py -m backend.main
# → http://localhost:8001

# 4. AI Platform (отдельный терминал)
cd ..\aitech
py -m app.main
# → http://localhost:8000
```

---

## 15. .env.example (wiretech-crm)

```env
# CRM
WIRETECH_CRM_PORT=8001
WIRETECH_JWT_SECRET=change-me-same-as-aitech
WIRETECH_SESSION_HOURS=168
WIRETECH_ADMIN_PASSWORD=admin123

# Интеграция с AI
WIRETECH_AI_URL=http://127.0.0.1:8000
WIRETECH_INTEGRATION_SECRET=change-me-shared-secret
WIRETECH_DOCS_DIR=../aitech/docs

# SLA
WIRETECH_WORK_HOURS_START=09:00
WIRETECH_WORK_HOURS_END=18:00
WIRETECH_SLA_CHECK_INTERVAL_MIN=5
```

---

## 16. Тестовые данные (seed)

| Логин | Пароль | Отдел | Роль |
|-------|--------|-------|------|
| admin | admin123 | — | admin |
| director | dir123 | management | management |
| head_wh | wh123 | warehouse | head |
| wh1 | wh1123 | warehouse | employee |
| head_prod | prod123 | production | head |
| otk1 | otk123 | otk | employee |

---

## 17. Критерии приёмки (Definition of Done)

### MVP (Фаза 1)
1. Admin создаёт пользователей и назначает head отделов.
2. Director создаёт заявку «Склад: выдача материалов» → submit.
3. head_wh видит заявку в «На принятие» → accept → assign wh1.
4. wh1 выполняет → submit-review.
5. head_wh approve → completed.
6. director close → closed.
7. Admin видит 10+ записей в audit log по этой заявке.
8. Вложенный PDF доступен участникам, недоступен посторонним.

### Интеграция (Фаза 4)
1. В карточке заявки — привязан документ из aitech/docs.
2. Кнопка «Спросить AI» возвращает ответ с sources.
3. AI и CRM используют один JWT (SSO).

---

## 18. Риски и mitigations

| Риск | Mitigation |
|------|------------|
| Дублирование users в двух БД | Shared JWT + скрипт sync; целевой — один auth service |
| CRM и AI на одном GPU | Очередь Ollama (уже есть в aitech) |
| SQLite не тянет 100+ users | PostgreSQL на Фазе 5 |
| Сложные маршруты (5 отделов) | v2: матрица; v1: один целевой отдел |
| Audit раздувается | Retention policy + архив (v2) |

---

## 19. Связь с текущим aitech — что НЕ трогать

- Не встраивать CRM-таблицы в `aitech/data/app.db`.
- Не смешивать инженерные чаты AI с корпоративными чатами CRM.
- BOM/CAD/RAG логику не переносить в CRM.
- Добавлять в aitech **только** `/api/integration/*` endpoints (Фаза 4).

---

## 20. Резюме для разработчика

| Вопрос | Ответ |
|--------|-------|
| Где делать проект? | **`C:\Users\adminwt\Desktop\Dimash\wiretech-crm\`** — отдельная директория |
| Как связать с AI? | REST API + shared JWT + общая `docs/` + webhook events |
| С чего начать? | Фаза 1: users + departments + requests + state machine + audit |
| Стек | FastAPI + SQLite + HTML/JS (как aitech) |
| Порт CRM | 8001 (AI остаётся на 8000) |

---

*Документ подготовлен для WireTech. При изменении требований — обновлять версию в шапке.*
