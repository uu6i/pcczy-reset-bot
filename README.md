# PCCZY Reset Bot

Telegram webhook service for Instagram password reset.

## Render

- Build: `pip install -r requirements.txt`
- Start: `gunicorn ig_reset_webhook:app --bind 0.0.0.0:$PORT --workers 1 --threads 8 --timeout 120`
- Health: `GET /health`
- Webhook: `POST /webhook/<WEBHOOK_SECRET>`

State is persisted to a private GitHub repository through the GitHub Contents API using `STATE_GITHUB_TOKEN`. Required env vars:

- `BOT_TOKEN`
- `WEBHOOK_SECRET`
- `STATE_GITHUB_TOKEN`
- `STATE_GITHUB_REPO`
- `ADMIN_ID`

## Keep-alive ping

A background thread pings `RENDER_EXTERNAL_URL/health` every `SELF_PING_INTERVAL` seconds (default 600) so the free Render service does not spin down from inactivity. Override the target with `SELF_PING_URL` if needed.
# Trigger redeploy Wed Dec 30 17:59:29 IST 2026
# Cookie refresh Wed Dec 30 20:35:36 IST 2026
# Cookie fix Wed Dec 30 20:38:27 IST 2026
# Fresh cookies redeploy Wed Dec 30 20:39:45 IST 2026
