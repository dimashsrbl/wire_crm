# Integration contract between wiretech-crm and aitech

See `api_ai_full.md` for the full AI Platform API.

CRM → AI (with `X-WireTech-Secret`):

- `GET {AI_URL}/api/integration/health`
- `POST {AI_URL}/api/integration/ask` — main «Спросить AI»
- `GET {AI_URL}/api/documents` — knowledge base list

CRM proxy for the SPA:

- `GET /api/integration/health`
- `GET /api/integration/docs`
- `POST /api/integration/ai/ask`

Shared env:

- `WIRETECH_AI_URL=http://192.168.10.133:8000`
- `WIRETECH_INTEGRATION_SECRET=…`

Swagger: http://192.168.10.133:8000/docs
