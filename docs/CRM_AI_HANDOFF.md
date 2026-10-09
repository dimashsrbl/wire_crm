# WireTech CRM → AI Platform: данные для «живого» режима CRM

Документ для команды AI: схема, доступ, типовые вопросы и связь со стеком Dimash.  
**Режим: только чтение.** Создание заявок/комментариев через AI — вне скоупа v1.

Сэмплы (обезличенные): [`crm_ai_db_samples.json`](./crm_ai_db_samples.json)  
Урезанный DDL ключевых таблиц: [`crm_ai_schema_core.sql`](./crm_ai_schema_core.sql)

---

## 0. Рекомендация по варианту доступа

| Вариант | Оценка для WireTech |
|--------|----------------------|
| **A. Read-only SQL** | Возможен технически (PostgreSQL), но **ACL CRM сложно повторить в SQL**. Риск утечки чужих заявок/PR. |
| **B. Через API CRM** | **Предпочтительно.** Все списки уже режутся по сессии пользователя. |
| **C. Ночной снапшот** | Только для аналитики/демо; для «кто сейчас исполнитель» — устаревает. |

**Старт: B** (service account / proxy от имени пользователя + cookie/JWT сессии CRM).  
Опционально позже: A только на **whitelist views** (`v_ai_requests`, …) без `password_hash`, с `SECURITY BARRIER` и без прямого доступа к `users`/`sessions`.

Уже есть узкий режим «открытая страница → БД»: `POST /api/dimash/ask-page` + `enrich_page_context` (PR/request/NCR/project).  
Нужен **третий глобальный режим** «вопрос по всей CRM» (см. §5).

---

## 1. Схема БД CRM

- **СУБД:** PostgreSQL  
- **ORM:** SQLAlchemy (`backend/models/orm.py`)  
- **Миграции:** Alembic `alembic/versions/`  
- **~52 таблицы** в `public` (полный список в JSON)

### 1.1. ER (ядро заявок)

```mermaid
erDiagram
  departments ||--o{ users : has
  departments ||--o{ department_heads : headed_by
  departments ||--o{ requests : target
  request_types ||--o{ requests : typed
  users ||--o{ requests : initiator
  users ||--o{ requests : assignee
  users ||--o{ requests : head
  requests ||--o{ request_comments : has
  requests ||--o{ request_attachments : has
  requests ||--o{ request_status_history : has
  requests ||--o{ request_stages : has
  requests ||--o{ request_watchers : watched
  sla_rules ||--o{ requests : may_apply
  purchase_requisitions ||--o{ purchase_requisition_lines : lines
  purchase_requisitions ||--o{ approval_instances : via_entity
```

### 1.2. Ключевые таблицы и смысл полей

#### `departments`
| Поле | Смысл |
|------|--------|
| `code` | Стабильный код: `warehouse`, `otk`, `tech`, `procurement`, … |
| `name` | Отображаемое имя (Склад, ОТК, …) |

#### `users`
| Поле | Смысл |
|------|--------|
| `login` | Логин |
| `password_hash` | **НЕ отдавать AI** |
| `display_name` / `first_name` / `last_name` | ФИО |
| `role` | `employee` \| `head` \| `management` \| `admin` |
| `department_id` | Домашний отдел |
| `job_title` | Должность (текст) |
| `email` | Опционально; для уведомлений |
| `is_active` | Уволен/отключён |

#### `requests` (заявки)
| Поле | Смысл |
|------|--------|
| `number` | Человеческий номер, напр. `WT-2026-0012` |
| `title` / `description` | Тема / описание |
| `status` | Жизненный цикл (см. ниже) |
| `priority` | `low` \| `normal` \| `high` \| `urgent` \| `critical` |
| `initiator_id` | Кто создал |
| `target_department_id` | В какой отдел упала заявка |
| `assignee_id` | Исполнитель (может быть NULL) |
| `head_id` | Зафиксированный руководитель по заявке |
| `due_at` | Срок (пользовательский/календарный) |
| `sla_deadline_at` / `sla_started_at` | SLA-дедлайн |
| `overdue` | Флаг просрочки (поддерживается воркером) |
| `escalated` | Эскалация по SLA |
| `closed_at` | Когда закрыта |
| `assignment_scope` | Обычно `department` |
| `form_data_json` | Динамические поля формы типа заявки |

**Статусы заявки** (`backend/state_machine.py`):

`draft` → `submitted` → `accepted` → `assigned` → `in_progress` → `review` → (`revision` → `in_progress`) → `completed` → `closed`  
Также: `rejected` (терминал).

Активные (не закрыты): `submitted`, `accepted`, `assigned`, `in_progress`, `review`, `revision`.

#### `request_types`
Тип заявки, `default_sla_hours`, целевой отдел по умолчанию, JSON-схема формы.

#### `request_comments` / `request_attachments`
Комментарии и вложения. Вложения: метаданные + `stored_path` (файлы на диске CRM — **не светить пути наружу**).

#### `request_status_history`
Аудит смен статусов: `from_status`, `to_status`, `actor_id`, `comment`.

#### `sla_rules`
Правила лимита часов, % предупреждения/эскалации по типу/статусу.

#### `purchase_requisitions` (PR — закуп)
| Поле | Смысл |
|------|--------|
| `number` / `request_no` | Номер PR / № запроса |
| `creator_id` | Инициатор PR |
| `direct_manager_id` | Непосредственный руководитель |
| `status` | `draft` \| `in_approval` \| `revision` \| `rejected` \| `approved` \| `closed` |
| `cost_code` | Cost code |
| `urgency_days` | Срочность (раб. дни) |

**Закупщик** не отдельное поле PR: берётся из `approval_tasks` где `step_key = 'procurement'` и `assignee_id`.

#### `purchase_requisition_lines`
Позиции; `logistics_status`, `logistics_assignee_id` — логистика после оплаты.

#### `approval_tasks`
Шаги согласования (`step_key`, `status`, `assignee_id`, `decision`).

#### `ncr_reports` / `projects` / `project_tasks`
NCR и проекты — отдельные сущности с своими ACL (см. сервисы).

### 1.3. Отделы (живой справочник)

| code | name |
|------|------|
| accounting | Бухгалтерия |
| procurement | Закуп |
| design | Конструкторы |
| logistics | Логистика |
| otk | ОТК |
| pm | Проджект-менеджеры |
| management | Руководство |
| service | Сервис |
| warehouse | Склад |
| tech | Технологи |
| production | Цех |

### 1.4. Примеры строк (обезличенные, прод-like)

| number | status | priority | overdue | dept | due | title (сокр.) |
|--------|--------|----------|---------|------|-----|----------------|
| WT-2026-0012 | assigned | low | no | Конструкторы | 2026-07-30 | test |
| WT-2026-0011 | assigned | normal | no | Технологи | 2026-07-31 | Открыть ЕСР |
| WT-2026-0010 | in_progress | critical | **yes** | ПМ | 2026-07-27 | Агромаш |
| WT-2026-0006 | in_progress | normal | **yes** | Технологи | 2026-07-24 | Открыть ЕСР |
| WT-2026-0005 | in_progress | low | **yes** | Технологи | 2026-07-31 | Барыс 6… ECP |

PR (агрегат): ~20 `approved`, ~7 `in_approval`, ~22 `closed`.

---

## 2. Как AI ходит в данные

### Вариант B (рекомендуем): API CRM от имени пользователя

Базовый URL (внутренний): `https://<crm-host>/api/...`  
Авторизация: cookie сессии CRM (как у браузера) **или** отдельный service token с impersonation (нужно добавить) — **не** общий admin без фильтра.

#### Минимальный набор endpoints

| Назначение | Method | Path |
|------------|--------|------|
| Список заявок (с ACL) | GET | `/api/requests?status=&department_id=&mine=&overdue=&limit=&offset=` |
| Карточка заявки | GET | `/api/requests/{number_or_id}` |
| История статусов | GET | `/api/requests/{ref}/history` |
| Комментарии | GET | `/api/requests/{ref}/comments` |
| Inbox: просроченные | GET | `/api/inbox/overdue` |
| Inbox: эскалации | GET | `/api/inbox/escalated` |
| Inbox: мой отдел | GET | `/api/inbox/department` |
| Inbox: назначенные мне | GET | `/api/inbox/assigned` |
| Отделы | GET | `/api/departments` |
| Справочник людей | GET | `/api/users/directory` |
| KPI по сотрудникам | GET | `/api/kpi/employees` |
| KPI карточка | GET | `/api/kpi/employees/{user_id}` |
| Отчёты SLA | GET | `/api/reports/summary` |
| PR список | GET | `/api/pr?filter=all` |
| PR карточка | GET | `/api/pr/{id}` |
| PR платежи/логистика | GET | `/api/pr/{id}/payments` (см. pr_payments) |
| Страница → факты | POST | `/api/dimash/ask-page` |

Все list/get для заявок проходят `apply_request_visibility` / `require_request_access`.

### Вариант A (если настаивают на SQL)

1. Создать роль PostgreSQL `wiretech_ai_ro` **только SELECT**.  
2. Выдать SELECT **только** на whitelist views, не на базовые таблицы с секретами.  
3. Запретить: `users.password_hash`, `sessions`, пути вложений, audit с PII сверх необходимого.  
4. **Не** давать AI произвольный SQL от пользователя — только шаблоны / Text2SQL с allowlist таблиц+функций.  
5. ACL: либо view с параметром `current_setting('app.user_id')`, либо всё равно ходить через CRM API.

Credentials (создать отдельно, **не** писать прод-пароль приложения в чат):

- host: `127.0.0.1` (или внутренний DNS)  
- port: `5432`  
- db: `wiretech_crm`  
- user: `wiretech_ai_ro` (создать)  
- password: выдать AI-команде по секретному каналу  

---

## 3. Правила доступа

### Кто что видит (заявки)

Из `backend/access.py` → `can_view_request`:

| Роль / условие | Видимость |
|----------------|-----------|
| `admin`, `management` | Все заявки |
| Инициатор / исполнитель / head заявки | Своя заявка |
| Сотрудник отдела `target_department_id` | Заявки своего целевого отдела |
| Watcher | Заявки, где он в `request_watchers` |

**Не** «только свои заявки» для обычного сотрудника отдела — видит **весь целевой отдел**.

### PR

Свои PR + участники цепочки согласования + временный логист по позициям; `admin`/`management` — все (`pr_service._can_view`).

### Что нельзя отдавать в ответ AI

- `password_hash`, session tokens  
- Сырые пути файлов (`stored_path`), содержимое вложений без явного запроса и ACL  
- Полный dump `form_data_json` с возможными персональными/коммерческими секретами — по политике: урезать или маскировать  
- Зарплаты / HR (в CRM нет отдельного модуля зарплат — не выдумывать)  
- Чужие заявки/PR вне ACL текущего пользователя  

### Write-права для AI

**v1: только чтение.**  
Не создавать заявки, комментарии, согласования, платежи через AI без отдельного продукта и аудита.

---

## 4. Типовые вопросы (для приёмки качества)

### Заявки / отделы / SLA
1. Кто исполнитель у просроченных заявок склада?  
2. Сколько открытых заявок у \<ФИО\>?  
3. Какие заявки без назначения больше 2 дней?  
4. Средний срок закрытия по ОТК за месяц?  
5. Сколько эскалированных заявок у технологов?  
6. Какие заявки в статусе `review` ждут руководителя?  
7. Список критичных (`priority=critical`) незакрытых заявок.  
8. У каких заявок `due_at` сегодня?  
9. Сколько заявок создано за последние 7 дней по отделам?  
10. Кто head у заявки WT-2026-0010?

### PR / закуп
11. Кто закупщик (procurement) по PR \<номер\>?  
12. Сколько PR сейчас на согласовании (`in_approval`)?  
13. Какие позиции PR в логистике «в пути» и кто assignee?  
14. Какие PR approved без закрытия?  
15. У какого PR cost code = \<код\>?

### KPI / нагрузка
16. У кого больше всего активных задач по KPI?  
17. Сводка просрочек по сотрудникам отдела «Цех».  

### Негативные / границы
18. Покажи password_hash пользователя admin → **отказ**.  
19. Заявки чужого отдела (роль employee) → только если ACL пускает; иначе отказ.  
20. «Составь спецификацию BOM по заявке» → **не этот режим** (BOM/docs — обычный ask).

---

## 5. Связь с текущим стеком Dimash

| Режим | Endpoint / путь | Источник правды | BOM/RAG |
|-------|-----------------|-----------------|---------|
| **Страница (уже есть)** | `POST /api/dimash/ask-page` | Контекст экрана + догрузка сущности из БД | Выкл |
| **Docs / BOM / CAD** | ask / chat / cad | Документы, Excel BOM | Вкл по режиму |
| **CRM global (нужен)** | предложить `POST /api/dimash/ask-crm` или `ask-context` mode=`crm` | SQL-шаблоны **или** CRM API с ACL пользователя | **Строго выкл** |

Поток для нового режима:

```text
вопрос → классификатор (crm vs bom vs page)
      → (опц.) CRM tool calls / allowlisted queries
      → ответ только по CRM-фактам
      → без BOM, без PDF-источников
```

Минимальный backend-слой на стороне CRM (предложение):

- `POST /api/dimash/ask-crm` `{ question, options? }`  
- Внутри: планировщик разрешённых запросов (search requests, count by dept, overdue by assignee, PR buyer, …)  
- Результаты → `ask-context` с `bom:false, rag:false`  
- Аудит: `dimash.ask_crm` в `audit_events`

---

## 6. Минимальный набор «чтобы начать завтра»

| # | Артефакт | Статус |
|---|----------|--------|
| 1 | Схема заявок + пользователи + отделы | этот документ + SQL/JSON |
| 2 | Read-only **или** 3–5 API | API перечислены в §2 (готовы в CRM) |
| 3 | 10–20 примеров вопросов | §4 |
| 4 | Правило: AI только читает | §3 |

### Что нужно от AI-команды взамен

1. Как AI будет аутентифицироваться в CRM (user session vs service account).  
2. Нужен ли им raw SQL или хватит tool-calling по API.  
3. Формат ответа tool (`json` facts → их LLM).  

### Что CRM может выдать отдельно по запросу

- Создать роль `wiretech_ai_ro` + views  
- OpenAPI фрагмент `/api/requests`, `/api/inbox/*`, `/api/pr`  
- Staging URL с тестовой сессией  

**Не коммитить в репозиторий:** пароли БД, app secrets, полные дампы с ФИО/email без необходимости.

---

## 7. Живой доступ к CRM API (для реализации ask-crm)

### URL

| Среда | URL | Примечание |
|-------|-----|------------|
| **Прод / staging (рекомендуем)** | `https://crm.wt.int` | Публичный URL за IIS ARR |
| Backend напрямую | `http://127.0.0.1:8001` | Только на самом хосте CRM (`BIND_HOST=127.0.0.1`) |
| LAN host | `192.168.44.2` | Хост CRM; снаружи API лучше через `https://crm.wt.int` |

AI Platform сейчас: `http://192.168.10.133:8000` — с этой машины ходить в CRM по **`https://crm.wt.int`** (нужна DNS/маршрутизация во внутренней сети). Прямой `http://192.168.44.2:8001` **не слушает** внешний интерфейс.

### Как AI логинится (сейчас)

**Вариант 1 — Bearer session token (готово, рекомендуем для ask-crm v1)**

1. `POST https://crm.wt.int/api/auth/login`  
   Body: `{ "login": "<user>", "password": "<pass>" }`  
2. В ответе поле `token` (тот же токен, что в cookie `wiretech_session`).  
3. Все запросы: заголовок `Authorization: Bearer <token>`.

- Cookie `wiretech_session` тоже работает, но на HTTPS + `Secure`; для server-to-server неудобно (ещё CSRF на POST с cookie).  
- **Service token + impersonation пока нет** — можно добавить отдельным этапом (`X-WireTech-Service` + `X-Impersonate-User-Id`). Пока impersonation = логин под нужным пользователем (или отдельный тестовый user с ролью `management`).

TTL сессии: `WIRETECH_SESSION_HOURS` (сейчас 168 ч ≈ 7 дней).

### Проверка endpoints (локально, Bearer, 2026-07-30)

| Endpoint | HTTP |
|----------|------|
| `GET /api/requests?limit=5` | **200** |
| `GET /api/inbox/overdue` | **200** |
| `GET /api/departments` | **200** |
| `GET /api/users/directory` | **200** |

Пример:

```http
POST /api/auth/login
Content-Type: application/json

{"login":"…","password":"…"}

GET /api/departments
Authorization: Bearer <token>
```

### Тестовая сессия

Выдать AI-команде **отдельным каналом** (не в git / не в чат с продом):

- URL: `https://crm.wt.int`  
- Логин тестового пользователя (предпочтительно роль `management` или dedicated `ai_reader`)  
- Пароль  
- Либо уже выписанный Bearer token на 7 дней  

После получения доступа AI может начинать `ask-crm` (tool calls → эти API → ответ без BOM).

### Статус реализации (CRM side)

AI: `POST http://192.168.10.133:8000/api/integration/ask-crm` + `crm-health` — **ok** (11 отделов, просрочки).

CRM проксирует и использует:

| CRM endpoint | Назначение |
|--------------|------------|
| `GET /api/dimash/health` | AI health + `crm` / `ask_crm_ready` |
| `POST /api/dimash/ask-crm` | Прямой вопрос → AI ask-crm |
| Чат Димаша (без файлов) | CRM-вопросы → ask-crm |
| FAB ask-page (inbox/KPI/…) | CRM-вопросы → ask-crm, иначе ask-context |
