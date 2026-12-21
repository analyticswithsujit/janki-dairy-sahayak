# Changelog

All notable changes. Dates are IST.

## [0.3.0] - 2026-12-21: production hardening

### Added
- Voice barge-in: the reply is spoken from a background task; customer speech stops the audio.
- Rate limits in Postgres (login per IP and per account, turns per user across chat, voice and
  WhatsApp, text-to-SQL, voice sockets).
- `/health/live`, `/health/ready` (alias `/readyz`), JSON logs with `request_id`, per-turn
  `stt_ms` / `agent_ms` / `tts_ms`.
- LLM retries with jittered backoff; one text-to-SQL self-correction on SQL errors (never on a
  firewall block, permission error or timeout).

### Fixed
- Same-day stock is returned when an order is cancelled, released or a no-show (database trigger).
- "Today" is the shop's date (IST) everywhere, including text-to-SQL; it used to flip at 05:30 IST in UTC.
- Backtests use prior festival lifts only; learned lifts leaked the future (0.5 to 1.1 WAPE points).
- Forecast item codes are fixed across fit and predict.

## [0.2.0] - 2026-12-21: WhatsApp, Excel, customer onboarding

### Added
- WhatsApp ordering by text and voice note through the Meta Cloud API webhook (HMAC-checked,
  deduplicated), and a local simulator at `/whatsapp-demo`.
- Automatic Excel workbook for the shopkeeper after every order change; optional Google Sheet.
- New customers give name, type, address and landmark before their first order; delivery range by
  area distance; customer tiers (Naya, Regular, Normal, Dhyan dein).

### Fixed
- 0.5 kg was written as "1 kg" in the Excel export.

## [0.1.0] - 2026-12-19: first complete system

### Added
- Architecture doc and ADRs; Postgres schema with Row Level Security; Patna festival calendar.
- JWT roles (customer, shopkeeper, delivery); order tools with read-back; sqlglot SQL firewall;
  grounded replies with a number check; no-show reminders, call alerts and auto-release.
- Streaming voice: Silero VAD (ONNX), faster-whisper partials, WebSocket, edge-tts; STT eval.
- Demand forecasting (seasonal naive, calendar naive, LightGBM) with a rolling backtest and prep plan.
- PWA storefront, shopkeeper dashboard and delivery list; CI, Dockerfile, Makefile.
