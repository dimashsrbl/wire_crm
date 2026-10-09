# FaceID — сервис распознавания лиц

Отдельный микросервис на той же машине, что и AI-платформа. Считает на CPU,
работает без интернета, ничего не знает про BOM/RAG/CAD.

- **База URL:** `http://192.168.10.133:8000`
- **Страница ручной проверки:** `http://192.168.10.133:8000/`
- **Проверка живости сервиса:** `GET /api/face/health`
- **Формат кадра:** JSON с `image_base64` либо `multipart/form-data` с полем `file`
- **Аутентификация:** если в `.env` задан `WIRETECH_FACE_SECRET`, все запросы
  требуют заголовок `X-WireTech-Secret`. Пока секрет пуст — заголовок не нужен.

## Что умеет

| Задача | Endpoint | Смысл |
|--------|----------|-------|
| Регистрация | `POST /api/face/enroll` | запомнить лицо человека по 1–N фото |
| Сверка 1:1 | `POST /api/face/verify` | «это точно сотрудник X?» → `true`/`false` |
| Поиск 1:N | `POST /api/face/identify` | «кто это из базы?» → person_id или ничего |
| Список людей | `GET /api/face/persons` | кто зарегистрирован и сколько фото |
| Удалить человека | `DELETE /api/face/persons/{id}` | вместе со всеми векторами |
| Вкл/выкл человека | `POST /api/face/persons/{id}/active` | `{"active": false}` — не участвует в поиске |
| Индексация архива | `POST /api/face/archive/index` | пройти папку с фото и запомнить все лица |
| Поиск по архиву | `POST /api/face/archive/search` | найти файлы, где есть это лицо |
| Журнал проверок | `GET /api/face/checks?limit=50` | аудит: время, вердикт, score, живость |

## Главный сценарий: пропуск по лицу

### 1. Зарегистрировать сотрудника

```http
POST /api/face/enroll
Content-Type: application/json

{
  "person_id": "crm-user-42",
  "display_name": "Иванов И.И.",
  "external_id": "42",
  "images_base64": ["<base64 фото 1>", "<base64 фото 2>"]
}
```

Ответ:

```json
{
  "ok": true,
  "person_id": "crm-user-42",
  "samples_total": 2,
  "added": [{ "file": "image_0.jpg", "embedding_id": "…", "detect_score": 0.93 }],
  "rejected": []
}
```

`person_id` — ваш ключ, удобно ставить идентификатор пользователя CRM.
`external_id` — любое второе поле для связки, возвращается в каждом ответе.
2–3 фото с разных ракурсов заметно повышают устойчивость узнавания.

### 2. Проверить человека на месте

```http
POST /api/face/verify
Content-Type: application/json

{
  "person_id": "crm-user-42",
  "image_base64": "<кадр с камеры>",
  "camera_id": "turnstile-1",
  "client": "gate-app"
}
```

Ответ — тот самый `true`/`false` плюс объяснение:

```json
{
  "match": true,
  "person_id": "crm-user-42",
  "display_name": "Иванов И.И.",
  "external_id": "42",
  "score": 0.71,
  "threshold": 0.45,
  "liveness": { "enabled": true, "ok": true, "score": 0.99, "label": "live" },
  "face": { "bbox": [119, 113, 169, 239], "detect_score": 0.93 },
  "reason": null,
  "check_id": "8f2c…"
}
```

Решение принимайте **только по полю `match`**: в нём уже учтены и порог схожести,
и результат анти-спуфинга. Остальные поля нужны для логов и разбора инцидентов.

### 3. Если идентификатор заранее неизвестен

```http
POST /api/face/identify
Content-Type: application/json

{ "image_base64": "<кадр>", "top_k": 5, "camera_id": "lobby-1" }
```

Вернёт лучшего кандидата (`person_id`, `score`) и список ближайших. Если никто не
прошёл порог, `match: false` и `reason: "no_match"`.

## Почему отказ: поле `reason`

| Значение | Что случилось | Что показать человеку |
|----------|----------------|----------------------|
| `null` | всё хорошо | — |
| `below_threshold` | лицо не совпало с образцом | «Не удалось подтвердить личность» |
| `no_match` | в базе нет похожего лица | «Вы не зарегистрированы» |
| `empty_database` | база пуста | настроить систему |
| `person_not_enrolled` | у этого `person_id` нет фото | «Пройдите регистрацию» |
| `no_face` | лица в кадре не видно | «Посмотрите в камеру» |
| `face_too_small` | лицо меньше 80 px | «Подойдите ближе» |
| `liveness_failed:replay_attack` | съёмка с экрана | «Требуется живое присутствие» |
| `liveness_failed:print_attack` | распечатанное фото | «Требуется живое присутствие» |

## Живость (анти-спуфинг)

Проверка включена по умолчанию и срабатывает **до** сравнения лиц: подделку не
пропустит даже при идеальной схожести. Отключить для отдельного запроса можно
полем `liveness: "0"` — это нужно, когда вы сверяете готовый файл из архива,
который сам по себе не подтверждает присутствие человека. В ответе такая проверка
помечается `{"enabled": false, "label": "skipped"}`.

**Для турникетов, терминалов и любых живых сценариев живость отключать нельзя.**

## Пороги

Текущий порог совпадения — `0.45` по косинусной близости ArcFace. Это безопасный
старт, но финальное значение нужно подобрать на реальных фото сотрудников:

```powershell
.\.venv-face\Scripts\python.exe scripts\face_calibrate.py --folder "путь\к\фото"
```

Скрипт покажет распределение «свой против чужого» и предложит порог. Значение
ставится в `.env` как `WIRETECH_FACE_THRESHOLD`, сервис перезапускается.
Повышаете порог — меньше ложных пропусков, но больше отказов своим; понижаете —
наоборот.

## Вебхук: сервис сам сообщает о событиях

Если в `.env` задан `WIRETECH_FACE_WEBHOOK_URL`, после каждой сверки уходит POST:

```json
{
  "event": "face.verify",
  "at": "2026-08-08T10:15:00+00:00",
  "camera_id": "turnstile-1",
  "match": true,
  "person_id": "crm-user-42",
  "score": 0.71,
  "check_id": "8f2c…"
}
```

Подпись передаётся заголовком `X-WireTech-Secret` (значение
`WIRETECH_FACE_WEBHOOK_SECRET`). Отправка асинхронная и не блокирует ответ, а
последняя ошибка доставки видна в `GET /api/face/health` в поле
`webhook_last_error`.

## Примеры вызова

### PowerShell

```powershell
$base = "http://192.168.10.133:8010"
$photo = [Convert]::ToBase64String([IO.File]::ReadAllBytes("C:\photo\ivanov.jpg"))

# регистрация
$body = @{ person_id = "crm-user-42"; display_name = "Иванов И.И."; images_base64 = @($photo) } | ConvertTo-Json
Invoke-RestMethod -Uri "$base/api/face/enroll" -Method Post -ContentType "application/json" -Body $body

# сверка
$body = @{ person_id = "crm-user-42"; image_base64 = $photo; liveness = "0" } | ConvertTo-Json
(Invoke-RestMethod -Uri "$base/api/face/verify" -Method Post -ContentType "application/json" -Body $body).match
```

### curl (multipart, без base64)

```bash
curl -X POST http://192.168.10.133:8010/api/face/verify \
  -F person_id=crm-user-42 \
  -F camera_id=turnstile-1 \
  -F file=@frame.jpg
```

### Python

```python
import base64, requests

BASE = "http://192.168.10.133:8010"

def verify(person_id: str, image_path: str) -> bool:
    payload = {
        "person_id": person_id,
        "image_base64": base64.b64encode(open(image_path, "rb").read()).decode(),
        "camera_id": "turnstile-1",
    }
    result = requests.post(f"{BASE}/api/face/verify", json=payload, timeout=30).json()
    return bool(result["match"])
```

Готовый рабочий клиент лежит в репозитории: `scripts/face_client.py`
(`enroll`, `verify`, `identify`, `persons` из командной строки).

### JavaScript из браузера

```js
const response = await fetch("http://192.168.10.133:8010/api/face/verify", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ person_id: "crm-user-42", image_base64: dataUrl }),
});
const { match, score, reason } = await response.json();
```

`image_base64` принимает и чистый base64, и строку вида
`data:image/jpeg;base64,…` — префикс сервис отрезает сам. CORS открыт для всех
источников, так что звать можно прямо со страницы CRM.

## Важное про доступ с другой машины

**Порт.** Сервис слушает `0.0.0.0:8010`. Если с вашей машины он недоступен,
на хосте AI нужно один раз разрешить порт (PowerShell **от администратора**):

```powershell
New-NetFirewallRule -DisplayName "WireTech FaceID 8010" -Direction Inbound `
  -Protocol TCP -LocalPort 8010 -Action Allow -Profile Domain,Private
```

**Камера в браузере работает только в защищённом контексте.** Это ограничение
самих браузеров, а не сервиса: `getUserMedia` доступен на `localhost` или по
HTTPS, но не по `http://192.168.10.133:8010`. Отсюда три рабочих варианта:

1. Открывать страницу проверки на самом хосте AI как `http://127.0.0.1:8010/`.
2. Снимать кадр на своей странице (она у вас уже по HTTPS) и отправлять base64 в
   FaceID. Но прямой запрос с HTTPS-страницы на HTTP-адрес браузер заблокирует как
   mixed content, поэтому вызывайте FaceID **со своего бэкенда**, а не из браузера:
   браузер → ваш сервер (HTTPS) → FaceID (HTTP внутри сети). Это же правильнее и с
   точки зрения безопасности — секрет не уезжает в клиент.
3. Для тестов запустить Chrome с флагом
   `--unsafely-treat-insecure-origin-as-secure=http://192.168.10.133:8010`
   и `--user-data-dir=C:\temp\facetest`.

## Безопасность и персональные данные

Лица — биометрия, к ней применимы требования по персональным данным.

- Сервис хранит **математические векторы** (512 чисел), а не сами фотографии.
  Восстановить по вектору исходное лицо нельзя.
- Кадры проверок на диск не сохраняются, пока не включён
  `WIRETECH_FACE_SAVE_SNAPSHOTS=1`. Включайте только для разбора инцидентов.
- Все проверки пишутся в журнал (`GET /api/face/checks`): время, вердикт, score,
  живость, причина отказа, камера. Для биометрии журнал обязателен.
- Данные лежат локально в `data/faces.db` и наружу не уходят.
- Перед вводом в работу возьмите с сотрудников письменное согласие на обработку
  биометрии и задайте `WIRETECH_FACE_SECRET`, чтобы сервис не был доступен
  анонимно всем в локальной сети.

## Что сервис не делает

Не определяет пол, возраст и эмоции. Не ведёт распознавание в видеопотоке —
кадры присылает клиент (страница, приложение турникета или коннектор камеры).
Не решает, пускать ли человека: он отдаёт `match` и данные, а решение и запись в
CRM остаются за вашей стороной.
