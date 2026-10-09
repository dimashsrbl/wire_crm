Dinmukhammed Sarbalin, [28.07.2026 14:14]
# WireTech AI Platform — полное описание системы и API

> Базовый URL (этот ПК): http://192.168.10.133:8000  
> Режим сейчас: открытый бэк (WIRETECH_AUTH_DISABLED=1) — без логина и ролей.  
> Для CRM integration: заголовок X-WireTech-Secret: v7NtfJZqc2HzlwS1F4eRsWMPLhIGD9CBUjrYd0nbk53g8oaO

---

## 1. Зачем нужна система

Локальный (on-premise) ИИ-бэкенд для компании WireTech.

CRM / любой клиент может:

1. Спросить по документации — PDF, TXT, MD из docs/ (RAG: поиск + ответ модели)
2. Спросить по BOM — развернуть спецификацию Excel (SOVA, CTIS…)
3. Сгенерировать 3D — черновик STEP/STL по даташиту (CadQuery)
4. Управлять базой знаний — загрузить / удалить / переиндексировать документы
5. Вести чаты — история вопросов/ответов (опционально)
6. Скачивать артефакты — Excel BOM, STEP, STL, скрипты

Данные и модели не уходят в облако. LLM — через Ollama на этом же ПК (localhost:11434).

---

## 2. Как устроен ответ на вопрос

Вопрос (CRM / чат / /api/ask)
        │
        ├─► BOM?  → разворот Excel-спецификации (без LLM или с пояснением)
        ├─► CAD?  → даташит + LLM-код → CadQuery → STEP/STL
        └─► иначе RAG:
              поиск FTS + векторы по chunks
              извлечение чисел/фактов
              Ollama формулирует ответ + источники

Модели Ollama (пример):

| Модель | Роль |
|--------|------|
| qwen2.5:7b-instruct / deepseek-r1:14b | чат |
| nomic-embed-text | семантический поиск (если установлена) |
| qwen2.5vl:7b | vision для слайдов PDF |
| qwen2.5-coder:14b | генерация CadQuery |

---

## 3. Режим для CRM (сейчас)

В .env на AI:

WIRETECH_AUTH_DISABLED=1
WIRETECH_HOST=0.0.0.0
WIRETECH_PORT=8000
WIRETECH_INTEGRATION_SECRET=v7NtfJZqc2HzlwS1F4eRsWMPLhIGD9CBUjrYd0nbk53g8oaO

- Все `/api/*` (кроме integration) — без Bearer / без ролей  
- `/api/integration/*` — нужен заголовок X-WireTech-Secret  
- Ollama CRM не трогает — только AI Platform

В CRM .env:

WIRETECH_AI_URL=http://192.168.10.133:8000
WIRETECH_INTEGRATION_SECRET=v7NtfJZqc2HzlwS1F4eRsWMPLhIGD9CBUjrYd0nbk53g8oaO

---

## 4. Полный список API

### 4.1. Система и health

#### GET /
Веб-UI чата (HTML). Для CRM не нужен.

#### GET /api/health
Публичный health. Без секрета.

Ответ:
{
  "ok": true,
  "ollama_up": true,
  "cad_ok": true,
  "cad_info": "2.8.0"
}

#### GET /api/ai/status
Статус стека ИИ: модели Ollama, vision/CAD, очередь GPU, auth.

Ответ (фрагмент):
{
  "ollama_up": true,
  "installed_models": ["qwen2.5:7b-instruct", "..."],
  "picked_chat": "...",
  "picked_vision": "qwen2.5vl:7b",
  "auth_enabled": false,
  "gpu_queue": {...}
}

#### GET /api/gpu/queue
Очередь запросов к GPU/Ollama (кто ждёт, кто активен).

---

### 4.2. Integration (CRM ↔️ AI)

Заголовок обязателен (если секрет задан в .env):

X-WireTech-Secret: v7NtfJZqc2HzlwS1F4eRsWMPLhIGD9CBUjrYd0nbk53g8oaO

#### GET /api/integration/health
Проверка секрета + живости AI.

{
  "ok": true,
  "service": "wiretech-ai",
  "ollama_up": true,
  "auth_enabled": false
}

#### POST /api/integration/ask  ★ основной для CRM
Вопрос к ИИ с опциональным контекстом заявки CRM.

Body:
{
  "question": "Какой клиренс у COBRA II?",
  "context": {
    "request_id": "WT-2026-0142",
    "department": "warehouse",
    "title": "Подготовка SOVA-50"
  }
}

Поля: question / query / content (любое из них).

Ответ:
{
  "ok": true,
  "answer": "**Ответ:** ...\n\nИсточники:\n...",
  "service": "wiretech-ai"
}

---

### 4.3. Быстрый вопрос без чата

#### POST /api/ask
То же, что integration ask, но без секрета (в открытом режиме).

Body:
{
  "question": "что нужно собрать для 10 SOVA",
  "chat_id": null
}

Ответ: { "ok": true, "answer": "..." }

---

### 4.4. Чаты и сообщения

#### GET /api/chats
Список чатов (в open-режиме — все).

[{ "id": "uuid", "title": "Новый чат", "created_at": "ISO8601" }]

#### POST /api/chats
Создать чат.

Body: { "title": "Вопрос по COBRA" }

Ответ: объект чата.

#### GET /api/chats/{chat_id}/messages
История сообщений чата.

Dinmukhammed Sarbalin, [28.07.2026 14:14]
[
  { "id": "...", "chat_id": "...", "role": "user", "content": "...", "created_at": "..." },
  { "id": "...", "chat_id": "...", "role": "assistant", "content": "...", "created_at": "..." }
]

#### POST /api/chats/{chat_id}/messages
Отправить сообщение → получить полный список сообщений (включая ответ ассистента).

JSON:
{ "content": "найди клиренс в кобра 2" }

multipart/form-data (с файлами):
- content — текст  
- files — один или несколько файлов (PDF, Excel, картинки…) — только для этого чата, не в общую базу

Ответ — массив всех сообщений чата.

#### GET /api/chats/{chat_id}/uploads
Список файлов, прикреплённых к чату.

---

### 4.5. Документы (база знаний docs/)

Форматы: .pdf, .txt, .md, .xlsx, .xlsm

#### GET /api/documents
Список проиндексированных документов.

[
  {
    "id": "uuid",
    "title": "COBRA II APC Operator.pdf",
    "source": "C:\\...\\docs\\...",
    "created_at": "...",
    "chunk_count": 10,
    "text_chars": 12000
  }
]

#### POST /api/documents/upload?vision=true
Загрузить файл в docs/ + проиндексировать.

multipart: поле file

Ответ: { "ok": true, "file": "...", "ingest": {...}, "embeddings": {...} }

#### DELETE /api/documents/{doc_id}?delete_file=false
Удалить из базы. delete_file=true — также удалить файл с диска в docs/.

#### POST /api/ingest?vision=true&reembed=false
Переиндексировать всю папку docs/.

- vision=true — vision для слайдов-картинок  
- reembed=true — пересчитать все embeddings  

Ответ: { "added": [...], "updated": [...], "warnings": [...], "embeddings": {...} }

---

### 4.6. BOM (спецификации)

Excel из docs/ индексируется при ingest. В чате/ask вопросы вида «собери 50 SOVA» обрабатываются автоматически.

#### GET /api/bom/explode?q=SOVA&count=1&purchase_only=false
Программный разворот сборки.

| Query | Смысл |
|-------|--------|
| q | Название / part number сборки |
| count | Количество комплектов |
| purchase_only | Только покупные позиции |

Ответ:
{
  "assembly": "...",
  "part_number": "...",
  "count": 1,
  "purchase_only": false,
  "result": "текстовый разворот..."
}

Скачивание Excel-разворотов — через /api/exports/{filename}.xlsx (если ассистент сгенерировал файл).

---

### 4.7. CAD (3D)

#### POST /api/cad/generate
Сгенерировать модель по текстовому запросу.

Body:
{
  "query": "корпус коннектора M12 10x5x3 мм по даташиту",
  "chat_id": null
}

Ответ: { "ok": true, "result": "markdown с ссылками", "artifacts": { "step": "...", "stl": "...", ... } }

#### GET /api/cad/exports/{export_id}
Метаданные CAD-экспорта (статус draft/approved/rejected).

#### POST /api/cad/exports/{export_id}/review
Подтвердить / отклонить черновик.

Body:
{ "status": "approved", "review_note": "размеры ок" }
или "rejected".

---

### 4.8. Скачивание файлов

#### GET /api/exports/{filename}
Скачать артефакт из data/exports/.

Разрешённые расширения: .xlsx, .step, .stp, .stl, .py

Пример: /api/exports/model_abc123.step

---

### 4.9. Auth / пользователи (оставлено, но при AUTH_DISABLED=1 не блокирует API)

#### POST /api/auth/login
{ "login": "admin", "password": "..." }
→ { "token": "...", "user": {...} }

#### POST /api/auth/logout  
#### GET /api/auth/me

#### GET /api/users  
#### POST /api/users — { "login", "password", "display_name?", "role?" }  
#### DELETE /api/users/{user_id}

В открытом режиме эти эндпоинты доступны без токена; роли не проверяются.

---

##image.png 5. Что умеет ассистент в тексте вопроса

| Тип запроса | Пример | Что происходит |
|-------------|--------|----------------|
| Документация | «клиренс COBRA II» | RAG + факты + ответ |
| BOM | «что нужно на 50 SOVA» | разворот BOM, часто Excel |
| CAD | «создай 3d модель M12…» | генерация STEP/STL |
| Общий | «кратко что в файле» + upload | контекст чата |

Источники в ответе: Источники: + chunk / путь файла.

---

## 6. Примеры вызовов из CRM (PowerShell)

### Health
Invoke-RestMethod http://192.168.10.133:8000/api/health

### Integration health
Invoke-RestMethod http://192.168.10.133:8000/api/integration/health `
  -Headers @{ "X-WireTech-Secret" = "v7NtfJZqc2HzlwS1F4eRsWMPLhIGD9CBUjrYd0nbk53g8oaO" }

Dinmukhammed Sarbalin, [28.07.2026 14:14]
### Спросить ИИ (рекомендуемый путь CRM)
$body = @{
  question = "Какой клиренс у COBRA II?"
  context  = @{ request_id = "WT-1"; department = "warehouse" }
} | ConvertTo-Json

Invoke-RestMethod http://192.168.10.133:8000/api/integration/ask `
  -Method POST -ContentType "application/json" -Body $body `
  -Headers @{ "X-WireTech-Secret" = "v7NtfJZqc2HzlwS1F4eRsWMPLhIGD9CBUjrYd0nbk53g8oaO" }

### Открытый ask (без секрета)
Invoke-RestMethod http://192.168.10.133:8000/api/ask `
  -Method POST -ContentType "application/json" `
  -Body (@{ question = "BOM SOVA на 2 комплекта" } | ConvertTo-Json)

### Список документов
Invoke-RestMethod http://192.168.10.133:8000/api/documents

### Переиндексация docs/
Invoke-RestMethod "http://192.168.10.133:8000/api/ingest?vision=true" -Method POST

### BOM explode
Invoke-RestMethod "http://192.168.10.133:8000/api/bom/explode?q=SOVA&count=10"

---

## 7. Таблица «эндпоинт → зачем CRM»

| Эндпоинт | Нужен CRM? | Зачем |
|----------|------------|--------|
| GET /api/health | да | liveness |
| GET /api/integration/health | да | секрет + AI alive |
| POST /api/integration/ask | да, главный | «Спросить AI» из заявки |
| POST /api/ask | опционально | то же без секрета |
| GET /api/documents | да | привязка документа к заявке |
| POST /api/documents/upload | да | залить регламент в базу |
| DELETE /api/documents/{id} | да | убрать документ |
| POST /api/ingest | да | обновить индекс |
| GET /api/bom/explode | опционально | прямой BOM без чата |
| POST /api/cad/generate | опционально | 3D из CRM |
| GET /api/exports/{file} | да | скачать Excel/STEP |
| чаты /api/chats* | опционально | если нужен диалог с историей |
| users / auth | нет (пока open) | вернуть позже |

---

## 8. Сервисы на AI-ПК

| Сервис | Порт | Для CRM |
|--------|------|---------|
| WireTech AI (этот бэк) | 8000 | стучится сюда |
| Ollama | 11434 | только AI, CRM не открывать |
| SQLite data/app.db | файл | внутри AI |

Папки: docs/ (знания), data/exports/ (файлы), data/uploads/ (вложения чатов).

---

## 9. Swagger

Интерактивная документация FastAPI:

- http://192.168.10.133:8000/docs  
- http://192.168.10.133:8000/redoc

---

## 10. Важно по безопасности

Сейчас бэк открыт для LAN (удобно стыковать CRM).  
Когда связка стабильна — вернуть WIRETECH_AUTH_DISABLED=0 и ходить только через:

- X-WireTech-Secret на /api/integration/*, и/или  
- Bearer-токены / API keys.

Firewall: порт 8000 только из сети CRM (192.168.44.2), не в интернет.

---

*Документ актуален для открытого режима интеграции с WireTech CRM.*

## 11. ЧТО НУЖНО ДОБАВИТЬ НА AI ДЛЯ CRM (срочно)

CRM уже шлёт вопрос по **текущей странице** и по **файлам** через чат.
Сейчас AI на ЛЮБОЙ такой вопрос за ~0.1с отвечает **BOM explode** (TYRE/ARLAN/SOVA…)
и **не вызывает LLM**. Из-за этого в CRM видны «дефолтные» шаблонные ответы.

### Нужен режим без роутера BOM/RAG/CAD

Вариант A — флаг в чате:

```http
POST /api/chats/{chat_id}/messages
Content-Type: application/json

{
  "content": "<вопрос + данные экрана от CRM>",
  "mode": "context_only",
  "disable_bom": true,
  "disable_rag": true,
  "disable_cad": true
}
```

Вариант B — отдельный integration-эндпоинт (предпочтительно):

```http
POST /api/integration/ask-context
X-WireTech-Secret: <секрет>

{
  "question": "кто исполнитель у просроченной заявки про ЕСР?",
  "context_text": "=== ДАННЫЕ ЭКРАНА CRM ===\n...\n=== КОНЕЦ ===",
  "options": { "bom": false, "rag": false, "cad": false }
}
```

Поведение:
1. **Не** запускать BOM explode / CAD / поиск по docs.
2. Отдать в Ollama только `question` + `context_text`.
3. Ответ модели без блока «Источники» и без чужих спецификаций.

Проверка (должно ответить про Серикбол / ЕСР, НЕ про TYRE/ARLAN):

```text
context_text = "WT-2026-0006 Открыть ЕСР, просрочена, исполнитель Дуйсенкул Серикбол"
question = "кто исполнитель у заявки про ЕСР?"
→ ожидаемо: Дуйсенкул Серикбол
```

CRM будет ходить сюда из `POST /api/dimash/ask-page`.
Пока режима нет — ask-page отвечает шаблоном CRM и ставит `"analysis": false`.

