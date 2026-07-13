# Integration contract between wiretech-crm and aitech

See `crm_tz.md` section 6 for full API contract.

CRM calls:
- `GET {AI_URL}/api/integration/docs`
- `POST {AI_URL}/api/integration/ai/query`

Shared env:
- `WIRETECH_INTEGRATION_SECRET`
